#!/usr/bin/env bash
# Sign and verify every RPM and DEB in a directory with the cbench release key.
#
# Usage: sign-packages.sh DIST_DIR
#
# Environment:
#   GPG_PRIVATE_KEY  ASCII-armored secret key, no passphrase (required). A
#                    passphrase-protected key fails loudly: nothing here can
#                    answer a prompt.
#   PUBLIC_KEY       public key the packages must verify against
#                    (default: RPM-GPG-KEY-cbench next to this script)
#   DEBSIG_POLICY    debsig-verify policy for the DEBs
#                    (default: cbench-debsig-policy.pol next to this script)
#
# Nothing outside a private temp directory is touched: no ~/.rpmmacros, no
# system rpm database, no /etc/debsig, no default GnuPG keyring. Every failure
# exits non-zero, and a package that is unsigned or signed by the wrong key
# fails verification instead of passing quietly.
#
# Needs: gpg, rpm (rpmsign), debsigs, debsig-verify.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
dist=${1:?usage: sign-packages.sh DIST_DIR}
: "${GPG_PRIVATE_KEY:?GPG_PRIVATE_KEY is not set}"
public_key=${PUBLIC_KEY:-$here/RPM-GPG-KEY-cbench}
policy=${DEBSIG_POLICY:-$here/cbench-debsig-policy.pol}

die() { echo "sign-packages: $*" >&2; exit 1; }

[ -d "$dist" ] || die "not a directory: $dist"
[ -f "$public_key" ] || die "public key not found: $public_key"
[ -f "$policy" ] || die "debsig policy not found: $policy"
for tool in gpg rpmsign rpm debsigs debsig-verify; do
    command -v "$tool" >/dev/null || die "required tool not installed: $tool"
done

# Recursive: each CI artifact is downloaded into its own subdirectory, so two
# packages can share a file name (the fpm and native DEBs do).
mapfile -t rpms < <(find "$dist" -type f -name '*.rpm' | sort)
mapfile -t debs < <(find "$dist" -type f -name '*.deb' | sort)
[ "${#rpms[@]}" -gt 0 ] || die "no .rpm files in $dist"
[ "${#debs[@]}" -gt 0 ] || die "no .deb files in $dist"

work=$(mktemp -d)
trap 'gpgconf --kill gpg-agent 2>/dev/null || true; rm -rf "$work"' EXIT
export GNUPGHOME="$work/gnupg"
mkdir -m 700 "$GNUPGHOME"
# debsigs calls plain `gpg --detach-sign` with no --digest-algo, and gpg's
# default can be SHA1, which current gpg then refuses to verify. debsigs has no
# option that reaches its gpg call, so set it globally for this private home.
echo 'digest-algo SHA256' > "$GNUPGHOME/gpg.conf"

printf '%s' "$GPG_PRIVATE_KEY" | gpg --batch --quiet --import \
    || die "could not import GPG_PRIVATE_KEY"

# Exactly one secret key, and it must be the key users verify against.
mapfile -t secret_fprs < <(gpg --batch --with-colons --list-secret-keys \
    | awk -F: '/^fpr/ && !seen++ {print $10} /^sec/ {seen=0}')
[ "${#secret_fprs[@]}" -eq 1 ] || die "expected 1 secret key, found ${#secret_fprs[@]}"
fpr=${secret_fprs[0]}
public_fpr=$(gpg --batch --with-colons --show-keys "$public_key" \
    | awk -F: '/^fpr/ {print $10; exit}')
[ "$fpr" = "$public_fpr" ] \
    || die "signing key $fpr is not the published key $public_fpr ($public_key)"
grep -q "id=\"$fpr\"" "$policy" \
    || die "$policy does not name signing key $fpr (update it after a key rotation)"
echo "signing with key $fpr"

# ---- RPM: default rpm macros plus the key; no __gpg_sign_cmd override. rpm 6
# changed that command's arguments, so overriding it breaks across versions.
rpm_opts=(--define "__gpg /usr/bin/gpg" --define "_gpg_name $fpr"
          --define "_gpg_digest_algo sha256")
# rpm 6 signs in a new format by default, which rpm 4.x (EL8, EL9, Ubuntu 24.04)
# does not see at all: to them the package is unsigned. --rpmv4 writes the
# classic header signature every rpm reads, and rpm 6 still verifies it.
# Older rpm has no such option (and already writes that format).
rpmsign_help=$(rpmsign --help 2>&1 || true)
case $rpmsign_help in
    *--rpmv4*) rpm_opts+=(--rpmv4) ;;
esac
for pkg in "${rpms[@]}"; do
    rpmsign "${rpm_opts[@]}" --addsign "$pkg" || die "rpmsign failed: $pkg"
    echo "signed: $pkg"
done

# Verify against a private rpm database holding only the published key. rpm
# --checksig exits 0 for an unsigned package ("digests OK"), so exit status
# alone proves nothing: require the signatures to be reported OK.
rpmdb="$work/rpmdb"
mkdir -p "$rpmdb"
rpm --dbpath "$rpmdb" --import "$public_key" || die "could not import $public_key"
for pkg in "${rpms[@]}"; do
    out=$(rpm --dbpath "$rpmdb" --checksig "$pkg" 2>&1) || true
    echo "$out"
    case $out in
        *"NOT OK"*|*NOKEY*) die "bad or unverifiable signature: $pkg" ;;
        *"signatures OK"*) ;;
        *) die "$pkg is not signed" ;;
    esac
    # Checking with the rpm that signed proves nothing about older rpm. The
    # classic RSA header signature is what they read; it must name our key.
    sig=$(rpm -qp --qf '%{RSAHEADER:pgpsig}' "$pkg" 2>/dev/null) || sig=
    keyid=${fpr: -16}
    case ${sig,,} in   # rpm prints the key id in lower case
        *"${keyid,,}"*) ;;
        *) die "$pkg has no RSA header signature for $keyid (rpm 4.x would see it as unsigned): '$sig'" ;;
    esac
done

# ---- DEB: origin signature, verified with debsig-verify against the policy.
# (debsigs --verify is unimplemented in the Debian/Ubuntu package.)
for pkg in "${debs[@]}"; do
    debsigs --sign=origin --default-key="$fpr" "$pkg" || die "debsigs failed: $pkg"
    echo "signed: $pkg"
done

mkdir -p "$work/debsig/policies/$fpr" "$work/debsig/keyrings/$fpr"
cp "$policy" "$work/debsig/policies/$fpr/cbench.pol"
gpg --batch --export "$fpr" > "$work/debsig/keyrings/$fpr/debsig.gpg"
for pkg in "${debs[@]}"; do
    debsig-verify --policies-dir "$work/debsig/policies" \
                  --keyrings-dir "$work/debsig/keyrings" "$pkg" \
        || die "DEB signature did not verify: $pkg"
    echo "verified: $pkg"
done

echo "OK: signed and verified ${#rpms[@]} RPM(s) and ${#debs[@]} DEB(s)"
