#!/bin/sh
# Stage a self-contained Linux / SteamOS package of one linked game (a game_<slug> binary from the desktop build).
#
#   tools/package_linux.sh BUILD_DIR SLUG [OUTDIR]       # -> OUTDIR/<slug>-linux-x86_64.tar.gz (default OUTDIR: dist)
#
# The package holds the binary, a launcher that keeps the battery save under $XDG_DATA_HOME, a .desktop file and a README.
# It needs the system's SDL2 (SteamOS ships it). The game contains the original's code: keep the package private.
set -e
build=${1:?usage: package_linux.sh BUILD_DIR SLUG [OUTDIR]}
slug=${2:?usage: package_linux.sh BUILD_DIR SLUG [OUTDIR]}
out=${3:-dist}
bin=$build/platform/desktop/game_$slug
[ -x "$bin" ] || { echo "missing $bin (build the game_$slug target with -DNRT_DESKTOP=ON)" >&2; exit 1; }
stage=$out/$slug
rm -rf "$stage"
mkdir -p "$stage/bin"
cp "$bin" "$stage/bin/game_$slug"
strip "$stage/bin/game_$slug" 2>/dev/null || true

cat > "$stage/run.sh" <<EOF
#!/bin/sh
# Launcher: fullscreen, 8:7 pixel aspect optional with NRT_PAR=1, battery save in the user's data directory.
here=\$(dirname "\$(readlink -f "\$0")")
data=\${XDG_DATA_HOME:-\$HOME/.local/share}/nesrecomp1
mkdir -p "\$data"
exec "\$here/bin/game_$slug" --fullscreen --sav "\$data/$slug.sav" \${NRT_PAR:+--par} "\$@"
EOF
chmod +x "$stage/run.sh"

cat > "$stage/$slug.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$slug (recompiled)
Exec=sh -c 'exec "\$(dirname "\$(readlink -f "%k")")/run.sh"'
Categories=Game;
Terminal=false
EOF

cat > "$stage/README.txt" <<EOF
$slug - native build made by nesrecomp1 (x86-64 Linux, needs SDL2).

Run: ./run.sh      Keys: arrows, X = A, Z = B, Right Shift = Select, Enter = Start, F1 reset, F2 power cycle, Esc quit.
Game controllers (SDL_GameController, also through Steam Input) work for both players.

Steam Deck, Gaming Mode: switch to Desktop Mode, Steam > Games > Add a Non-Steam Game, browse to run.sh, then set
the controller layout to "Gamepad". The save file is \${XDG_DATA_HOME:-~/.local/share}/nesrecomp1/$slug.sav.
EOF

tar -C "$out" -czf "$out/$slug-linux-x86_64.tar.gz" "$slug"
ls -l "$out/$slug-linux-x86_64.tar.gz"
