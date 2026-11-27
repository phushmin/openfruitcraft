#!/usr/bin/env python3
"""One-time export of static game data from the live server into server/data/."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fruitcraft_api import FruitcraftClient

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'server', 'data')
os.makedirs(OUT, exist_ok=True)

udid = json.load(open(os.path.join(HERE, 'account.json')))['udid']
c = FruitcraftClient(udid=udid)

EXPORTS = {
    'cards.json': 'cards/cardsjsonexport',
    'fruits.json': 'cards/fruitsjsonexport',
    'heroitems.json': 'cards/heroitemsjsonexport',
    'combos.json': 'metadata/CardComboData.json',
    'constants.json': 'device/constants',
    'achievements.json': 'achievements/achievementsjsonexport',
    'shopitems.json': 'store/getshopitems',
    'lang_combo_fa.json': 'i18n/fa-IR/CardComboLanguage.json',
    'lang_combo_en.json': 'i18n/en-US/CardComboLanguage.json',
    'lang_fruit_fa.json': 'i18n/fa-IR/BaseFruitLanguage.json',
    'lang_fruit_en.json': 'i18n/en-US/BaseFruitLanguage.json',
    'lang_hero_fa.json': 'i18n/fa-IR/BaseHeroItemsLanguage.json',
    'lang_hero_en.json': 'i18n/en-US/BaseHeroItemsLanguage.json',
    'lang_tut_fa.json': 'i18n/fa-IR/Tutorial.json',
    'lang_tut_en.json': 'i18n/en-US/Tutorial.json',
    'tutorial.json': 'metadata/TutorialData.json',
    'tutorial2.json': 'metadata/TutorialDataSecondVersion.json',
    'errors_fa.json': 'i18n/fa-IR/ErrorMessages.json',
    'errors_en.json': 'i18n/en-US/ErrorMessages.json',
}
for fname, ep in EXPORTS.items():
    try:
        r = c.request(ep)
        if r.get('status'):
            data = r.get('data')
        else:
            print(f'-- {ep}: status false, skipping')
            continue
        path = os.path.join(OUT, fname)
        json.dump(data, open(path, 'w'), ensure_ascii=False)
        print(f'ok {ep} -> {fname} ({len(json.dumps(data))} bytes)')
    except Exception as e:
        print(f'ERR {ep}: {e}')
