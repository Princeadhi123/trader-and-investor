"""The Python tools of the Day Trader skill, unchanged.

Copied from https://github.com/Jakeschincariol/day-trader-skill (MIT, see LICENSE in this folder).
The day trader calls their functions in the skill's own order:

    scan.py         Chart Scanner    which stocks are liquid and moving
    news.py         News Monitor     headlines and 8-K filings
    entry.py        Entry Timer      the first closed bar above the opening range
    exit.py         Exit Planner     stop and target, set before the entry
    timemachine.py  Time Machine     10,000 replays and the setup's own history
    size.py         Budget Manager   shares that fit the maximum loss
    check.py        Risk Manager     PASS or BLOCK, before any order

To update them, copy the newer files over these.
"""
