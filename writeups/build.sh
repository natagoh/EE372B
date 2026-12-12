#!/usr/bin/env bash
# Build both EE372B writeups (datasheet + IEEE report) from the current plots.
#   ./build.sh   -> datasheet/datasheet.pdf, report/report.pdf
# Regenerate the plots first if the data changed (IEEE style is what gets copied):
#   cd "../final data" && for f in plot_simulations plot_overlay plot_psrr plot_load_regulation \
#       plot_line_regulation plot_line_transient plot_load_transient plot_startup_scope \
#       plot_bgr_temp; do
#       python $f.py --ieee; done
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p figures
cp "../final data/plots/ieee/"*.pdf figures/
cp ../ee372b-ldo-testbench.pdf figures/schematic.pdf
# appendix B of the report: the figures-only deck (rebuild it first with ../slides/build.sh)
cp ../slides/figures_only.pdf figures/figures_only_slides.pdf
for doc in datasheet report; do
  (cd "$doc" && latexmk -pdf -interaction=nonstopmode -halt-on-error "$doc.tex" >/dev/null) \
    && echo "Built $(pwd)/$doc/$doc.pdf"
done
