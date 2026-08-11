PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
UDEVDIR ?= /etc/udev/rules.d

.PHONY: all install uninstall

all:
	@echo "Nothing to build. Run 'make install' (with sudo if installing to system paths) to install."

install:
	install -d $(DESTDIR)$(BINDIR)
	install -m 755 sc580-cli.py $(DESTDIR)$(BINDIR)/sc580
	install -d $(DESTDIR)$(UDEVDIR)
	install -m 644 99-aula-sc580.rules $(DESTDIR)$(UDEVDIR)/99-aula-sc580.rules
	@if command -v udevadm >/dev/null 2>&1; then \
		echo "Reloading udev rules..."; \
		udevadm control --reload-rules && udevadm trigger || true; \
	fi
	@echo "Successfully installed sc580 to $(BINDIR)/sc580 and udev rules to $(UDEVDIR)/99-aula-sc580.rules"

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/sc580
	rm -f $(DESTDIR)$(UDEVDIR)/99-aula-sc580.rules
	@if command -v udevadm >/dev/null 2>&1; then \
		echo "Reloading udev rules..."; \
		udevadm control --reload-rules && udevadm trigger || true; \
	fi
	@echo "Successfully uninstalled sc580 and udev rules."
