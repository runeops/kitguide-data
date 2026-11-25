# itemdb fixtures

Tiny copies of the Forever client tables (build 1.60.1.71091 column names):
ItemSparse (subset of columns), Item, and three real RandPropPoints rows
(item levels 40, 41, 47). 275010 and 10769 carry their real stat allocations;
the warcraft-forever connector gives +15 Spell Power / +21 Spirit and
+20 Spell Healing / +8 Intellect / +7 Spell Damage for them (25 Nov 2026).
90001-90003 are synthetic (plate helm, a bag that must be skipped, and an
unknown stat id 131 that must be dropped).

ItemSet.csv / ItemSetSpell.csv: one synthetic set (id 7, two items, bonus rows at 2 (twice) and 4 pieces)
for `compute_sets`.
