# Local verification entry point. This repository has no CI, so `make verify`
# is the reproducible gate to run from the repository root before handing off.
#
# - contracts: cargo test (the pinned nightly toolchain is selected by rust-toolchain.toml)
# - backend:   uv run pytest (creates/syncs .venv on first run)
# - frontends: yarn lint --no-fix, after a one-time yarn install when node_modules
#              is absent. A fresh install needs Node 18-22: Vue CLI pulls in
#              @achrinza/node-ipc, whose engine range rejects Node 23+.
#              Both apps have a Node-run unit suite (`yarn test`): the governance
#              console, investor-data rendering, CSV export, CMS sanitization
#              and the CSP policy. A scenario that needs a browser stays manual
#              and is tracked in docs/security-test-matrix.md.
#
# `--no-fix` is intentional: plain `yarn lint` rewrites files, and a verification
# target must not modify the checkout.
#
# `verify-log-encryption` is deliberately NOT part of `verify`: it describes the
# host that runs the daemon, and neither a developer laptop nor CI has an
# encrypted DockerRootDir. It is a production/ops gate (deviation D-06, see
# docs/log-retention.md §5). Run it on the Docker host; it is read-only, needs no
# root, and exits 0 PASS / 2 FAIL / 3 Docker unavailable.

.PHONY: verify verify-contracts verify-backend verify-frontend verify-log-encryption

verify: verify-contracts verify-backend verify-frontend

verify-contracts:
	cd stellar_contracts && cargo test

verify-backend:
	cd apitokenStellar && uv run pytest

verify-frontend:
	@for app in superWebAdminStellar superWebStellar; do \
		if [ ! -d "$$app/node_modules" ]; then \
			node_major=$$(node -p "process.versions.node.split('.')[0]"); \
			if [ "$$node_major" -lt 18 ] || [ "$$node_major" -gt 22 ]; then \
				echo "error: $$app needs Node 18-22 to install dependencies (found $$node_major)."; \
				echo "       @achrinza/node-ipc, pulled in by Vue CLI, rejects Node 23+."; \
				echo "       Switch with 'nvm use 22' and run make verify again."; \
				exit 1; \
			fi; \
			echo "==> $$app: installing dependencies"; \
			( cd "$$app" && yarn install --frozen-lockfile ) || exit 1; \
		fi; \
		echo "==> $$app: lint"; \
		( cd "$$app" && yarn lint --no-fix ) || exit 1; \
		echo "==> $$app: unit tests"; \
		( cd "$$app" && yarn test ) || exit 1; \
	done

# At-rest encryption of Docker's log storage (deviation D-06). Read-only host
# check: resolve DockerRootDir and prove it sits on LUKS/dm-crypt. Not part of
# `verify`; see the header. Use `scripts/verify-log-encryption.sh --json` in
# automation and `--help` for the full contract.
verify-log-encryption:
	scripts/verify-log-encryption.sh
