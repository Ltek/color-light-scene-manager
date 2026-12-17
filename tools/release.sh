#!/usr/bin/env bash
# Release Color Light & Scene Manager: set the version, test, commit as LTek, tag.
#   tools/release.sh <version> "summary"      (CHANGELOG.md must already start with "## v<version>")
# The push is separate and needs the user's go:  git push origin main <version>
set -euo pipefail
V="${1:?version, e.g. 2026.12.16.1}"; MSG="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; CC=custom_components/color_light_manager
cd "$ROOT"
[[ "$V" =~ ^[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]+$ ]] || { echo "version must be YYYY.MM.DD.BUILD"; exit 1; }
[ "${V%.*}" = "$(date -u +%Y.%m.%d)" ] || { echo "the date in $V isn't today (UTC)"; exit 1; }
grep -m1 '^## v' CHANGELOG.md | grep -qx "## v$V" || { echo "CHANGELOG.md's newest entry must be '## v$V'"; exit 1; }
git rev-parse -q --verify "refs/tags/$V" >/dev/null && { echo "tag $V exists"; exit 1; }
grep -qiE '^(current build|version):' README.md && { echo "README carries a build number"; exit 1; }
python3 - "$V" <<'PY'
import json, re, sys
v = sys.argv[1]
p = "custom_components/color_light_manager/manifest.json"; m = json.load(open(p)); m["version"] = v
open(p, "w").write(json.dumps(m, indent=2) + "\n")
p = "custom_components/color_light_manager/const.py"; s = open(p).read()
s = re.sub(r'VERSION: Final = "[^"]*"', f'VERSION: Final = "{v}"', s); open(p, "w").write(s)
PY
sed -i "s|^// Version: v.*|// Version: v$V|" $CC/frontend/color-light-manager-panel.js
node --check $CC/frontend/color-light-manager-panel.js
# The card ships with the integration: same version, load probe and its tests.
# The card ships with the integration: the source (src/) gets the version, then the build makes the card and its
# editor (minified, with .gz); the load probe and the card tests run on the built files, and on the source.
SRC=$CC/frontend/src/color-light-scene-card.js
CARD=$CC/frontend/color-light-scene-card.js
sed -i -e "s|^// Version: v.*|// Version: v$V|" -e "s|^const BUILD_NUMBER = '.*';|const BUILD_NUMBER = 'v$V';|" $SRC
node --check $SRC
[ -d tools/node_modules ] || (cd tools && npm ci --no-audit --no-fund)
node tools/build_card.mjs
node --check $CARD && node --check $CC/frontend/color-light-scene-card-editor.js
node /shared/user/code/_tests/probe.mjs "$ROOT/$CARD"
node /shared/user/code/_tests/clsc-card.test.mjs "$ROOT/$CARD"
node /shared/user/code/_tests/clsc-card.test.mjs "$ROOT/$SRC" | tail -1
cmp -s $CC/strings.json $CC/translations/en.json || { echo "translations/en.json differs from strings.json"; exit 1; }
~/.venvs/color-light-manager/bin/python -m pytest -q -p no:cacheprovider
find . -name __pycache__ -prune -exec rm -rf {} +
git add -A
git -c user.name=LTek -c user.email=1626802+Ltek@users.noreply.github.com commit -q -m "v$V${MSG:+: $MSG}"
git tag "$V"
echo "RELEASED color-light-scene-manager v$V: push with  git -C $ROOT push origin main $V"
