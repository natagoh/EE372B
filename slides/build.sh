#!/usr/bin/env bash
# Rebuild the Beamer deck: copy the current IEEE-style plots, then compile.
#   ./build.sh            -> slides/main.pdf
# Regenerate the plots first if the data changed:
#   cd "../final data" && for f in plot_psrr plot_load_regulation plot_line_regulation \
#       plot_line_transient plot_load_transient; do python $f.py --ieee; done
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p figures
cp "../final data/plots/ieee/"*.pdf figures/
latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex
echo "Built $(pwd)/main.pdf"
