"""kd-boundary study: structural boundary effects in KXBTC15M.
Three seams: (1) tick taper at 10c/90c, (2) round-number strikes, (3) settlement ties/edge cases.
Read-only over data/kalshi_corpus/. Run stages: spread|wholecent|ties|rounds|harvest|edgecases
Individual stage scripts live alongside this file (kd_boundary_<stage>.py copies in scratchpad).
Reproduces reports/kd_boundary.csv and findings/kd-boundary.md.
"""
import sys, subprocess, os
HERE=os.path.dirname(__file__)
STAGES={'spread':'kd_boundary_spread.py','wholecent':'kd_boundary_wholecent.py','wholecent2':'kd_boundary_wc2.py',
        'ties':'kd_boundary_ties.py','rounds':'kd_boundary_rounds.py','rounds2':'kd_boundary_round2.py',
        'placebo':'kd_boundary_placebo.py','harvest':'kd_boundary_harvest.py','edgecases':'kd_boundary_edgecases.py'}
if __name__=='__main__':
    which=sys.argv[1] if len(sys.argv)>1 else 'all'
    py=os.path.join(os.path.dirname(HERE),'.venv/bin/python')
    for k,f in STAGES.items():
        if which in ('all',k):
            print(f'=== {k} ==='); subprocess.run([py,os.path.join(HERE,f)],cwd=os.path.dirname(HERE))
