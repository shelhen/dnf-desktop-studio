"""Canonical display options shared by item editors and catalog filters."""
RARITY_OPTIONS = [
    ("全部品级", None), ("神话", 7), ("史诗", 4), ("传说", 6), ("勇者", 5),
    ("神器", 3), ("稀有", 2), ("高级", 1), ("普通", 0),
]
AMPLIFY_OPTIONS = [("无增幅", 0), ("红字力量", 3), ("红字智力", 4), ("红字体力", 1), ("红字精神", 2)]


def populate_grade_combo(combo, presets):
    combo.clear()
    for preset in presets:
        combo.addItem(preset["label"], preset["key"])
    combo.setCurrentIndex(max(0, combo.findData("superior_100")))


def populate_amplify_combo(combo):
    combo.clear()
    for label, value in AMPLIFY_OPTIONS:
        combo.addItem(label, value)
