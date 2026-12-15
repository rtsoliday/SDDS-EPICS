all:: check-deps EPICStoolkit.ps EPICStoolkit.pdf EPICStoolkit \
    APSRunControl.ps APSRunControl.pdf APSRunControl \
    APSlogDaemon.ps APSlogDaemon.pdf APSlogDaemon

# LaTeX and TeX4ht share auxiliary files in this directory.
.NOTPARALLEL:
COMMON = Makefile common-preamble.tex sddstoolkit.sty
TOOLKIT = $(filter-out APSRunControl.tex APSlogDaemon.tex,$(wildcard *.tex)) acquisitionControlRam.eps

# Some TeX4ht versions use the child filename as a nonexistent fragment
# of the parent index. Link "up" directly to the manual's index instead.
define fix_up_links
	@set -e; for page in $(1)/*.html; do \
	  sed 's|href="$(1)\.html#$(1)[^"]*\.html"|href="$(1).html"|g' "$$page" > "$$page.tmp"; \
	  mv "$$page.tmp" "$$page"; \
	done
endef

.PHONY: check-deps
check-deps:
	@command -v latex >/dev/null || (echo "Error: latex command not found. Install TeX Live packages." >&2; exit 1)
	@command -v dvips >/dev/null || (echo "Error: dvips command not found. Install TeX Live binaries." >&2; exit 1)
	@command -v ps2pdf13 >/dev/null || (echo "Error: ps2pdf13 command not found. Install Ghostscript." >&2; exit 1)
	@command -v htlatex >/dev/null || (echo "Error: htlatex command not found. Install TeX4ht." >&2; exit 1)
	@command -v convert >/dev/null || (echo "Error: convert command not found. Install ImageMagick." >&2; exit 1)
	@echo "All documentation build dependencies are available."

EPICStoolkit.ps: $(COMMON) $(TOOLKIT)
	rm -f EPICStoolkit.aux EPICStoolkit.dvi EPICStoolkit.log EPICStoolkit.toc EPICStoolkit.out
	latex EPICStoolkit
	latex EPICStoolkit
	dvips EPICStoolkit -o EPICStoolkit.ps

EPICStoolkit.pdf: EPICStoolkit.ps
	ps2pdf13 EPICStoolkit.ps EPICStoolkit.pdf

.PHONY: EPICStoolkit APSRunControl APSlogDaemon
EPICStoolkit: EPICStoolkit/EPICStoolkit.html
EPICStoolkit/EPICStoolkit.html: $(COMMON) $(TOOLKIT)
	mkdir -p EPICStoolkit
	htlatex EPICStoolkit "html,3" "" "-dEPICStoolkit/"
	if test -f acquisitionControlRam.png; then mv acquisitionControlRam.png EPICStoolkit/; fi
	test -s EPICStoolkit/acquisitionControlRam.png
	$(call fix_up_links,EPICStoolkit)
	rm -f *.html *.css *.4ct *.tmp *.dvi *.idv *.4tc *.lg *.xref *.log *.aux

APSRunControl.ps: $(COMMON) APSRunControl.tex rc.eps
	rm -f APSRunControl.aux APSRunControl.dvi APSRunControl.log APSRunControl.toc APSRunControl.out
	latex APSRunControl
	latex APSRunControl
	dvips APSRunControl -o APSRunControl.ps

APSRunControl.pdf: APSRunControl.ps
	ps2pdf13 APSRunControl.ps APSRunControl.pdf

APSRunControl: APSRunControl/APSRunControl.html
APSRunControl/APSRunControl.html: $(COMMON) APSRunControl.tex rc.eps rc.png
	mkdir -p APSRunControl
	htlatex APSRunControl "html,3" "" "-dAPSRunControl/"
	convert rc.eps APSRunControl/rc.png
	$(call fix_up_links,APSRunControl)
	rm -f *.html *.css *.4ct *.tmp *.dvi *.idv *.4tc *.lg *.xref *.log *.aux

APSlogDaemon.ps: $(COMMON) APSlogDaemon.tex
	rm -f APSlogDaemon.aux APSlogDaemon.dvi APSlogDaemon.log APSlogDaemon.toc APSlogDaemon.out
	latex APSlogDaemon
	latex APSlogDaemon
	dvips APSlogDaemon -o APSlogDaemon.ps

APSlogDaemon.pdf: APSlogDaemon.ps
	ps2pdf13 APSlogDaemon.ps APSlogDaemon.pdf

APSlogDaemon: APSlogDaemon/APSlogDaemon.html
APSlogDaemon/APSlogDaemon.html: $(COMMON) APSlogDaemon.tex
	mkdir -p APSlogDaemon
	htlatex APSlogDaemon "html,3" "" "-dAPSlogDaemon/"
	$(call fix_up_links,APSlogDaemon)
	rm -f *.html *.css *.4ct *.tmp *.dvi *.idv *.4tc *.lg *.xref *.log *.aux

clean::
	rm -f EPICStoolkit.aux EPICStoolkit.dvi EPICStoolkit.log EPICStoolkit.toc EPICStoolkit.ps EPICStoolkit.pdf EPICStoolkit.out
	rm -rf EPICStoolkit
	rm -f APSRunControl.aux APSRunControl.dvi APSRunControl.log APSRunControl.toc APSRunControl.ps APSRunControl.pdf APSRunControl.out
	rm -rf APSRunControl
	rm -f APSlogDaemon.aux APSlogDaemon.dvi APSlogDaemon.log APSlogDaemon.toc APSlogDaemon.ps APSlogDaemon.pdf APSlogDaemon.out
	rm -rf APSlogDaemon
