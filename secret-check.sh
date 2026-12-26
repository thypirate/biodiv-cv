#!/usr/bin/env bash
# Find likely secrets in a folder before an AI agent reads it.
# Usage: ./secret-check.sh [folder]
# It prints the file and line. It never prints the secret value.
set -u

dir="${1:-.}"
[ -d "$dir" ] || { echo "Not a folder: $dir"; exit 2; }

skip='(^|/)(\.git|node_modules|dist|build|\.next|\.cache|vendor|venv|\.venv)(/|$)'
found=0

echo "Secret check: $dir"
echo

echo "1. File names that often hold keys"
# Prune skipped folders up front. Walking node_modules first can take many minutes.
names=$(find "$dir" \( -name .git -o -name node_modules -o -name dist -o -name build -o -name .next \
     -o -name .cache -o -name vendor -o -name venv -o -name .venv \) -prune -o -type f \
  \( -name '.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' \
     -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name 'id_ecdsa*' \
     -o -name '*.p12' -o -name '*.pfx' -o -name '*.keystore' -o -name '*.jks' \
     -o -name '.npmrc' -o -name '.netrc' -o -name '.pgpass' -o -name '.htpasswd' \
     -o -name 'credentials*' -o -name 'secrets*' -o -name '*service-account*.json' \) -print 2>/dev/null \
  | grep -Ev "$skip" | grep -Ev '(^|/)\.env\.(example|sample|template)$' | sort)
if [ -n "$names" ]; then printf '%s\n' "$names" | sed 's/^/  NAME  /'; found=1; else echo "  none"; fi
echo

echo "2. Files that look like keys or passwords inside"
pats=$(mktemp); errs=$(mktemp)
cat > "$pats" <<'PAT'
-----BEGIN [A-Z ]*PRIVATE KEY-----
AKIA[0-9A-Z]{16}
ASIA[0-9A-Z]{16}
gh[pousr]_[A-Za-z0-9]{20,}
github_pat_[A-Za-z0-9_]{20,}
xox[baprs]-[A-Za-z0-9-]{10,}
sk-[A-Za-z0-9_-]{20,}
AIza[0-9A-Za-z_-]{30,}
eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.
([Aa][Pp][Ii]_?[Kk][Ee][Yy]|[Ss][Ee][Cc][Rr][Ee][Tt](_[A-Za-z_]+)?|[Tt][Oo][Kk][Ee][Nn])["']?[[:space:]]*[:=][[:space:]]*["'][A-Za-z0-9_./+=-]{12,}["']
([Aa][Pp][Ii]_?[Kk][Ee][Yy]|[Ss][Ee][Cc][Rr][Ee][Tt](_[A-Za-z_]+)?|[Tt][Oo][Kk][Ee][Nn])[[:space:]]*[:=][[:space:]]*[A-Za-z0-9_/+=-]{16,}[[:space:]]*$
((^|[^A-Za-z])[Pp][Aa][Ss][Ss]|[Pp][Aa][Ss][Ss][Ww]([Oo][Rr])?[Dd])["']?[[:space:]]*[:=][[:space:]]*["'][^[:space:]"']{6,}["']
((^|[^A-Za-z])[Pp][Aa][Ss][Ss]|[Pp][Aa][Ss][Ss][Ww]([Oo][Rr])?[Dd])=[^[:space:]"'().,]{6,}[[:space:]]*$
postgres(ql)?://[^[:space:]]+:[^[:space:]]+@
mysql://[^[:space:]]+:[^[:space:]]+@
mongodb(\+srv)?://[^[:space:]]+:[^[:space:]]+@
redis://[^[:space:]]*:[^[:space:]]+@
PAT

# This script holds the patterns as text, so skip itself to keep the output quiet.
# -f reads every pattern in one pass, including the one that starts with a dash.
hits=$(grep -rInE --binary-files=without-match \
  --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=dist --exclude-dir=build --exclude-dir=.next \
  --exclude-dir=.cache --exclude-dir=vendor --exclude-dir=venv --exclude-dir=.venv \
  -f "$pats" "$dir" 2>"$errs" | grep -Ev "$skip" | grep -Ev 'secret-check\.sh:' | cut -d: -f1,2 | sort -u)
rm -f "$pats"
if [ -s "$errs" ]; then echo "  WARNING: some files could not be scanned:"; sed 's/^/  /' "$errs"; found=2; fi
rm -f "$errs"

if [ -n "$hits" ]; then printf '%s\n' "$hits" | sed 's/^/  HIT   /'; found=1; else echo "  none"; fi
echo

if [ "$found" -eq 1 ]; then
  echo "RESULT: possible secrets found."
  echo "Open each file above. Remove the value, or move it out of reach, before you start."
  echo "Remember: the agent can read outside this folder too. Check your home folder for keys."
  exit 1
fi
if [ "$found" -eq 2 ]; then echo "RESULT: scan incomplete."; exit 2; fi
echo "RESULT: nothing obvious found."
echo "This is a rough scan, not proof. Keep keys out of the folder anyway."
exit 0
