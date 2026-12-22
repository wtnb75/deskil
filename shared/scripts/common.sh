#!/usr/bin/env bash
# Shared script. Plugins reference this file through relative symlinks.
set -euo pipefail

# `$0` may contain `..` (skills/<name>/../../scripts), so resolve the plugin directory
plugin_dir="$(cd "$(dirname "$0")/.." && pwd)"
echo "common.sh: hello from $(basename "$plugin_dir") (args: $*)"
