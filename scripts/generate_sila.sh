#!/usr/bin/env bash
# Regenerate algae_sim/sila/generated from the Feature definitions in
# algae_sim/sila/features. Run after editing any *.sila.xml; never edit the output.
# The code generator's own dependencies (black, jinja2, ...) stay out of the project:
# uvx runs it in a throwaway environment, pinned to the same SDK version.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf algae_sim/sila/generated
uvx --from 'sila2[codegen]==0.14.0' sila2-codegen generate-feature-files \
  -o algae_sim/sila/generated algae_sim/sila/features/*.sila.xml
echo "regenerated algae_sim/sila/generated"
