# Power BI setup scripts

Two scripts that set up the Power BI model in two pastes (after loading the `eiq` views from PostgreSQL):

1. `1_relationships.tmdl`: open **TMDL view** in Power BI Desktop, paste, **Apply**. Creates the 10 relationships
   (needs the `Module` and `Date` calculated tables from `docs/powerbi_build_spec.md` first).
2. `2_measures.dax`: open **DAX query view**, paste, **Run** (the result row shows the expected check values),
   then **Update model with changes** to save the 11 measures.

The dashboard file (`EscalationIQ.pbix`) goes in this folder.
