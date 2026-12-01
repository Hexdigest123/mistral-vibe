# Local fork helpers: `make build` builds a standalone from the current source
# (all patches included) and offers to install it as ~/.local/bin/vibes: the
# Rust TUI (vibe-rs) plus the PyInstaller vibe-app-server bundle it launches,
# and with the `acp` build feature the vibe-acp bundle as ~/.local/bin/vibes-acp.
# The Unified Harness is the only backend, so the installed binary needs no
# flags. The targets below cover vibe/cli-rust/; run from this dir so
# `uv run vibe-app-server` resolves.
M = --manifest-path vibe/cli-rust/Cargo.toml
BIN = vibe/cli-rust/target/release/vibe-rs
# Standalone app-server: PyInstaller onedir bundle the wrapper points vibe-rs at.
SPEC = vibe-app-server.spec
DIST_DIR = dist/$(SPEC:.spec=-dir)
# Fork feature (AGENTS.md "Fork features"): the `acp` build feature adds the
# PyInstaller vibe-acp bundle, installed behind ~/.local/bin/vibes-acp.
ACP_SPEC = vibe-acp.spec
ACP_DIST_DIR = dist/$(ACP_SPEC:.spec=-dir)
# Local install locations; override in Makefile.local if needed.
LOCAL_BIN_DIR ?= $(HOME)/.local/bin
LOCAL_BUNDLE_DIR ?= $(HOME)/.local/lib/vibes
PYINSTALLER = uv run --no-dev --group build pyinstaller
# Extra cargo flags, e.g. CARGO_BUILD_FLAGS=--no-default-features to drop `voice`.
CARGO_BUILD_FLAGS ?=
# Cargo flags for the tested binary: without `voice`, as CI tests it (no audio devices), so goldens compare against the same feature set.
TEST_CARGO_FLAGS ?= --no-default-features
export VIBE_APP_SERVER_CWD = .

# Local overrides
-include Makefile.local

# Set HARNESS_SRC to a local harness checkout to launch the app-server against its
# editable source instead of the harness pinned in pyproject.toml (path relative to
# VIBE_APP_SERVER_CWD); the guard only activates when that checkout exists.
HARNESS_SRC ?=
HARNESS_EDITABLE = $(if $(HARNESS_SRC),$(if $(wildcard $(HARNESS_SRC)/pyproject.toml),--with-editable $(HARNESS_SRC) ,),)
start run release profile-stress: export VIBE_APP_SERVER_CMD = uv run --quiet --python cpython>=3.12+gil $(HARNESS_EDITABLE)vibe-app-server --cli-plugins

# Set QUIET=1 for quiet test output: nextest prints only failures and the
# summary, and the golden pytest run gets -q.
QUIET ?=
QUIET_FLAGS = $(if $(QUIET),-q,)
NEXTEST_QUIET = $(if $(QUIET),--status-level none --final-status-level fail,)

.PHONY: start run build features build_rs install install_acp build_test build_debug release fmt fmt_check lint lint_test check clean sweep test test_rust test_golden store_golden profile-stress view-stress

# The golden snapshot pytest run, shared by `test` and `test_golden`.
GOLDEN_CMD = uv run --no-project --with "pyte==0.8.2" --with "rich==15.0.0" --with pytest --with pytest-timeout --with pytest-xdist \
	python -m pytest client-e2e/test_golden.py -n $(E2E_JOBS) --dist loadgroup --timeout 60 $(QUIET_FLAGS)
# Parallel workers (override with E2E_JOBS=N; loadgroup keeps a scenario's steps on one worker).
E2E_JOBS ?= 10

# `make run -- --resume`: make turns the args into goals, so swallow them with no-op rules.
RUN_ARGS = $(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))
ifneq ($(filter start run release,$(firstword $(MAKECMDGOALS))),)
$(eval $(RUN_ARGS):;@:)
endif

start:          ## Run the prebuilt production binary directly
	$(BIN) $(RUN_ARGS)

run:            ## Debug build + run
	RUST_BACKTRACE=1 cargo run $(M) --bin vibe-rs -- $(RUN_ARGS)

release:        ## Optimized build + run via cargo
	cargo run $(M) --release --bin vibe-rs -- $(RUN_ARGS)

# Extra args baked into the ~/.local/bin/vibes wrapper. Set from the goal's
# command line, so it propagates through the build -> install sub-makes.
VIBES_WRAPPER_ARGS ?=

FEATURES_CLI = uv run --no-project python pyinstaller/build_features.py

features:       ## Choose the optional features `make build` bundles (or FEATURES=a,b|all|none)
	$(FEATURES_CLI) select

build:          ## Optional-feature chooser, then standalone build (vibe-rs + PyInstaller app-server, + vibe-acp with the acp feature), then offer to install it as ~/.local/bin/vibes
	$(FEATURES_CLI) select
	uv sync --no-dev --group build $$($(FEATURES_CLI) extras)
	$(PYINSTALLER) --noconfirm $(SPEC)
	cargo build $(M) --release --bin vibe-rs $(CARGO_BUILD_FLAGS)
	@# vibe-acp bundles the vibe-rs just built for its `--setup` wizard.
	@if $(FEATURES_CLI) has acp; then \
		echo "Building vibes-acp ($(ACP_SPEC))"; \
		VIBE_ACP_RUST_TUI="$(CURDIR)/$(BIN)" $(PYINSTALLER) --noconfirm $(ACP_SPEC); \
	fi
	@extra=; if $(FEATURES_CLI) has acp; then extra=' and vibes-acp'; fi; \
	printf 'Install this build as %s/vibes%s? [Y/n] ' "$(LOCAL_BIN_DIR)" "$$extra"; \
	answer=; read -r answer < /dev/tty || true; \
	case $$answer in \
	n|N|no|NO) echo "Not installed. Build left in $(DIST_DIR)/ and $(BIN)" ;; \
	*) $(MAKE) --no-print-directory install VIBES_WRAPPER_ARGS='$(VIBES_WRAPPER_ARGS)' ;; \
	esac

install:        ## Install the last standalone build as ~/.local/bin/vibes (and ~/.local/bin/vibes-acp with the acp feature)
	@test -x $(DIST_DIR)/vibe-app-server || { echo "$(DIST_DIR)/vibe-app-server missing; run make build first" >&2; exit 1; }
	@test -x $(BIN) || { echo "$(BIN) missing; run make build first" >&2; exit 1; }
	mkdir -p "$(LOCAL_BUNDLE_DIR)" "$(LOCAL_BIN_DIR)"
	rm -rf "$(LOCAL_BUNDLE_DIR)/$(notdir $(DIST_DIR))" "$(LOCAL_BUNDLE_DIR)/vibe-dir"
	cp -R $(DIST_DIR) "$(LOCAL_BUNDLE_DIR)/$(notdir $(DIST_DIR))"
	# Copy then rename: overwriting a running vibe-rs fails with "Text file busy".
	cp $(BIN) "$(LOCAL_BUNDLE_DIR)/vibe-rs.new"
	mv -f "$(LOCAL_BUNDLE_DIR)/vibe-rs.new" "$(LOCAL_BUNDLE_DIR)/vibe-rs"
	printf '#!/bin/sh\nunset VIBE_APP_SERVER_CMD VIBE_APP_SERVER_CWD\nVIBE_APP_SERVER_BIN="%s" exec "%s" %s "$$@"\n' \
		"$(LOCAL_BUNDLE_DIR)/$(notdir $(DIST_DIR))/vibe-app-server" "$(LOCAL_BUNDLE_DIR)/vibe-rs" "$(VIBES_WRAPPER_ARGS)" > "$(LOCAL_BIN_DIR)/vibes"
	chmod +x "$(LOCAL_BIN_DIR)/vibes"
	@echo "Installed: $(LOCAL_BIN_DIR)/vibes -> $(LOCAL_BUNDLE_DIR)/vibe-rs"
	@if $(FEATURES_CLI) has acp; then $(MAKE) --no-print-directory install_acp; fi

install_acp:    ## Install the last vibe-acp build as ~/.local/bin/vibes-acp (the acp build feature)
	@test -x $(ACP_DIST_DIR)/vibe-acp || { echo "$(ACP_DIST_DIR)/vibe-acp missing; choose the acp feature (make features) and run make build" >&2; exit 1; }
	mkdir -p "$(LOCAL_BUNDLE_DIR)" "$(LOCAL_BIN_DIR)"
	rm -rf "$(LOCAL_BUNDLE_DIR)/$(notdir $(ACP_DIST_DIR))"
	cp -R $(ACP_DIST_DIR) "$(LOCAL_BUNDLE_DIR)/$(notdir $(ACP_DIST_DIR))"
	printf '#!/bin/sh\nunset VIBE_APP_SERVER_CMD VIBE_APP_SERVER_CWD\nexec "%s" "$$@"\n' \
		"$(LOCAL_BUNDLE_DIR)/$(notdir $(ACP_DIST_DIR))/vibe-acp" > "$(LOCAL_BIN_DIR)/vibes-acp"
	chmod +x "$(LOCAL_BIN_DIR)/vibes-acp"
	@echo "Installed: $(LOCAL_BIN_DIR)/vibes-acp -> $(LOCAL_BUNDLE_DIR)/$(notdir $(ACP_DIST_DIR))/vibe-acp"

build_rs:       ## Optimized vibe-rs release build only
	cargo build $(M) --release $(CARGO_BUILD_FLAGS)

build_test:     ## Release build in the CI configuration, used by every test target
	cargo build $(M) --release $(TEST_CARGO_FLAGS)

build_debug:    ## Debug build in the CI configuration, used by goldens when no release build exists
	cargo build $(M) --bins $(TEST_CARGO_FLAGS)

fmt:            ## Format
	cargo fmt $(M)

lint:           ## Clippy, warnings as errors
	cargo clippy $(M) --all-targets $(CARGO_BUILD_FLAGS) -- -D warnings

fmt_check:      ## Check formatting without writing
	cargo fmt $(M) --check

lint_test: fmt_check ## Format check + clippy in the CI configuration, with and without `voice`
	cargo clippy $(M) --all-targets $(TEST_CARGO_FLAGS) -- -D warnings
	cargo clippy $(M) --all-targets -- -D warnings

check: fmt lint ## Format + lint
	cargo check $(M) $(CARGO_BUILD_FLAGS)

clean:
	cargo clean $(M)

sweep:          ## Delete incremental sessions older than 7 days
	[ ! -d vibe/cli-rust/target/debug/incremental ] || find vibe/cli-rust/target/debug/incremental -maxdepth 1 -mindepth 1 -type d -mtime +7 -exec rm -rf {} +

test_rust:      ## Rust tests: pure `units` in one libtest process, the rest via cargo-nextest
	@cargo nextest --version >/dev/null 2>&1 || { echo "cargo-nextest missing: cargo install cargo-nextest --locked --version 0.9.146"; exit 1; }
	cargo nextest run $(M) $(TEST_CARGO_FLAGS) -E 'not binary(units)' $(NEXTEST_QUIET)
	cargo test $(M) $(TEST_CARGO_FLAGS) --test units $(QUIET_FLAGS)

test: build_test test_rust  ## Rust tests, then golden snapshots
	rm -rf client-e2e/goldens/_live
	$(GOLDEN_CMD)

test_golden: build_test ## Golden snapshot tests
	rm -rf client-e2e/goldens/_live
	$(GOLDEN_CMD)

store_golden: build_test ## Regenerate golden snapshots (all scenarios)
	uv run --no-project --with "pyte==0.8.2" --with "rich==15.0.0" python client-e2e/store_golden.py --all

STRESS_OUT ?= profile.stress.json

profile-stress: build_rs ## Profile an interactive vibe-rs session with samply (run /stress + scroll, then quit)
	samply record --save-only -o $(STRESS_OUT) -- $(BIN)

view-stress:    ## Open the interactive-session profile in the samply server
	samply load $(STRESS_OUT)
