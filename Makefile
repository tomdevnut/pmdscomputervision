SERVER := src/server
FIREBASE := src/firebase
FLUTTER := src/flutter
UV := uv run --project $(SERVER)
FUNCTIONS_VENV := $(FIREBASE)/functions/venv
EMULATORS := auth,functions,firestore,storage,eventarc

.PHONY: help studio studio-phone neural check lint test test-firebase test-apps ios sync

help: ## List the targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

studio: ## Open the inspection app in the browser
	$(UV) cadmatch studio

studio-phone: ## Same, and let a phone on this Wi-Fi send photos
	$(UV) cadmatch studio --lan

neural: ## Install the photorealistic view (Mac only, downloads PyTorch)
	uv sync --project $(SERVER) --inexact --extra neural

check: lint test ## Everything that needs no other tool

lint: ## Check style and common mistakes
	cd $(SERVER) && uv run ruff check . && uv run ruff format --check .
	$(UV) ruff check $(FIREBASE) && $(UV) ruff format --check $(FIREBASE)

test: ## Test the engine and the studio
	cd $(SERVER) && uv run --extra backend pytest

$(FUNCTIONS_VENV): $(FIREBASE)/functions/requirements.txt $(FIREBASE)/tests/requirements.txt
	uv venv --python 3.13 --allow-existing $@
	uv pip install --python $@/bin/python -r $(FIREBASE)/tests/requirements.txt
	@touch $@

# The first variable works around a crash of forked Python processes on macOS; the
# timeout covers the first import of freshly installed packages. The emulator starts every
# function in a shell and stops only the shell, so the Python inside is stopped here.
test-firebase: $(FUNCTIONS_VENV) ## Test functions, rules and worker (needs Java 25 and the Firebase CLI)
	trap 'pkill -f "$$(cd "$(CURDIR)"/$(FUNCTIONS_VENV) && pwd -P)/bin/functions-framework"' EXIT; \
	cd $(FIREBASE) && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES no_proxy='*' \
	FUNCTIONS_DISCOVERY_TIMEOUT=60 \
	firebase emulators:exec --project demo-cadmatch --only $(EMULATORS) \
	"functions/venv/bin/python -m pytest tests -q && \
	cd ../server && uv run --extra backend pytest tests/test_worker.py -n 0"

test-apps: ## Test both Flutter apps (needs Flutter)
	cd $(FLUTTER)/cad_match && flutter pub get && flutter analyze --no-fatal-infos && flutter test
	cd $(FLUTTER)/cad_match_webapp && flutter pub get && flutter analyze --no-fatal-infos && flutter test

ios: ## Compile the iPhone app without signing it (needs Xcode)
	cd $(FLUTTER)/cad_match && flutter build ios --no-codesign

sync: ## Copy the files shared by several apps from their originals
	cp $(SERVER)/cadmatch/studio/static/viewer.js $(SERVER)/cadmatch/studio/static/warp.js $(FLUTTER)/cad_match_webapp/web/viewer/
	cp $(SERVER)/cadmatch/studio/static/vendor/three.* $(FLUTTER)/cad_match_webapp/web/viewer/vendor/
	cp $(FLUTTER)/cad_match/lib/scan_result.dart $(FLUTTER)/cad_match_webapp/lib/
