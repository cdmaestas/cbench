include ../../make.def

VERSION=4.3.0
SRC=memtester-$(VERSION)
TAR=$(SRC).tar.gz
URL="http://pyropus.ca/software/memtester/old-versions/$(TAR)"

INSTALLDIR = $(hwtest_bin_dir)
INSTALLTARGETS = src/memtester

default: .make-$(SRC)

download: $(TAR)

$(TAR):
	$(call download-curl-url,$(URL))

$(SRC): $(TAR)
	$(call untar-src,$(TAR))
	# 4.3.0 defines globals in a header, which GCC 10 and later refuse to link
	sed -i.orig '1s/$$/ -fcommon/' $@/conf-cc
	ln -sf $@ src
	@[ -d $@ ] && touch $@

.make-$(SRC): $(SRC)
	$(MAKE) -C src all > .make-$(SRC) 2>&1
	@touch $@

clean:
	-$(MAKE) -C src clean > .make-$(SRC) 2>&1
	rm -f .make-$(SRC)

distclean:
	-/bin/rm -rf $(SRC) $(TAR) src .make-$(SRC)

install uninstall: default
	$(do-$@)

