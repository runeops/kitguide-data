# inventory fixtures (synthetic)

Synthetic SavedVariables in the exact Lua shapes the addons save (Mastercraft
Inventory.lua; EllesmereUIBags_Alts 0.12.0 Core/DB.lua and Core/Keys.lua under
research/euibags-alts/src). No real GUIDs, names or accounts.

- Testa Shaman: in both addons. Mastercraft bank says 500 Rugged Leather (8170),
  EllesmereUIBags_Alts bank says 20 (a disagreement the module must list);
  EUI has a Back slot item Mastercraft's gear scan lacks (equipped disagreement);
  auctions come from EUI only.
- Testo Druid: Mastercraft bags only (bank and mail unscanned -> unknown).
- Testi Hunter: EllesmereUIBags_Alts only (bags + equipped; bank/mail unscanned).
- Testn Ever: in the roster, in neither file (character_not_found warning).
- Testy Extra (Mastercraft) and Testu-Normal (a pre-0.10 EUI key without a full
  name) are not in the roster and must never appear.
