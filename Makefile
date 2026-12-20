APP := .build/ModelClutch.app
CONTENTS := $(APP)/Contents
MIN_MACOS := $(shell plutil -extract LSMinimumSystemVersion raw -o - Info.plist)
SWIFTC := xcrun swiftc -swift-version 5 -target $(shell uname -m)-apple-macosx$(MIN_MACOS)
RESOURCES := control.py catalog.py probes.py model_info.py discovery.py catalog.example.json
SOURCES := main.swift Controller.swift Setup.swift

.PHONY: build test dmg
build: .build/ModelClutch.icns
	mkdir -p $(CONTENTS)/MacOS $(CONTENTS)/Resources
	plutil -lint Info.plist
	cp Info.plist $(CONTENTS)/
	cp $(RESOURCES) .build/ModelClutch.icns .build/ModelClutch.iconset/MenuIcon@2x.png .build/ModelClutch.iconset/MenuIcon@3x.png $(CONTENTS)/Resources/
	$(SWIFTC) -O $(SOURCES) -o $(CONTENTS)/MacOS/ModelClutch
	otool -l $(CONTENTS)/MacOS/ModelClutch | awk '/minos/ { ok = ($$2 == "$(MIN_MACOS)") } END { exit !ok }'
	codesign --force --sign - $(APP)
	codesign --verify --strict $(APP)

.build/ModelClutch.icns: scripts/icon.swift
	mkdir -p .build/ModelClutch.iconset
	xcrun swift $< .build/ModelClutch.iconset
	iconutil -c icns .build/ModelClutch.iconset -o $@

test:
	/usr/bin/python3 -B -m unittest discover -s tests -v
	mkdir -p .build
	$(SWIFTC) -D TESTING $(SOURCES) tests/StatusTests.swift -o .build/StatusTests
	.build/StatusTests

dmg: build
	/bin/bash scripts/package.sh
