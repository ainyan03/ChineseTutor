"""発音レッスン（固定カリキュラム）。

文単位のドリル（items テーブル・SRS）とは別物で、ここに定義した語は items に入れない。
そのため今日の一覧（/api/today）や SRS の出題には決して混ざらない。
採点は /api/pronounce に lesson_item（下の item id）を渡して行い、発音履歴（pronunciations）には
lesson_item 列付きで残る（ドリルの集計からは除外し、レッスンの進捗はこの履歴から求める）。

各語の pinyin（声調記号）は手で書いた値で、起動時に pypinyin の読み（採点側の期待値）と一致するかを
検算する（tests: scripts/check_lessons.py）。軽声や多音字の紛らわしい語は避けている。
"""
from __future__ import annotations

LESSONS: list[dict] = [
    {
        "id": "zh-z", "title": "そり舌音 zh・ch・sh と z・c・s", "target": "zh ch sh ／ z c s",
        "desc": "zh・ch・sh は舌先を上の歯ぐきの少し奥（硬口蓋の手前）へ反らせて当てる。"
                "z・c・s は舌先を下の前歯の裏に置き、平らなまま息を出す。ch・c は息を強く出す有気音。",
        "items": [
            {"id": "zh-z-1", "hanzi": "老师", "pinyin": "lǎoshī", "ja": "先生", "focus": "sh（そり舌）"},
            {"id": "zh-z-2", "hanzi": "公司", "pinyin": "gōngsī", "ja": "会社", "focus": "s（平舌）"},
            {"id": "zh-z-3", "hanzi": "长城", "pinyin": "Chángchéng", "ja": "万里の長城", "focus": "ch（そり舌・有気）が 2 回"},
            {"id": "zh-z-4", "hanzi": "草莓", "pinyin": "cǎoméi", "ja": "いちご", "focus": "c（平舌・有気）"},
            {"id": "zh-z-5", "hanzi": "中国", "pinyin": "Zhōngguó", "ja": "中国", "focus": "zh（そり舌・無気）"},
            {"id": "zh-z-6", "hanzi": "四十", "pinyin": "sìshí", "ja": "40", "focus": "s と sh の続け読み"},
        ],
    },
    {
        "id": "n-l", "title": "n と l", "target": "n ／ l",
        "desc": "n は舌先を上の歯ぐきに付けたまま鼻から息を出す（鼻音）。"
                "l は舌先を歯ぐきに付け、舌の両脇から息を流す。日本語のラ行のように弾かない。",
        "items": [
            {"id": "n-l-1", "hanzi": "南方", "pinyin": "nánfāng", "ja": "南の地方", "focus": "n"},
            {"id": "n-l-2", "hanzi": "蓝色", "pinyin": "lánsè", "ja": "青色", "focus": "l"},
            {"id": "n-l-3", "hanzi": "牛奶", "pinyin": "niúnǎi", "ja": "牛乳", "focus": "n が 2 回"},
            {"id": "n-l-4", "hanzi": "流利", "pinyin": "liúlì", "ja": "流暢だ", "focus": "l が 2 回"},
            {"id": "n-l-5", "hanzi": "能力", "pinyin": "nénglì", "ja": "能力", "focus": "n → l"},
            {"id": "n-l-6", "hanzi": "年龄", "pinyin": "niánlíng", "ja": "年齢", "focus": "n → l（どちらも 2 声）"},
        ],
    },
    {
        "id": "u-v", "title": "ü の音（u との対比）", "target": "ü ／ u",
        "desc": "ü は「イ」の舌の位置のまま唇だけを小さく丸めて突き出す。u は舌を奥へ引いて唇を丸める「ウ」。"
                "j・q・x・y の後ろの u は ü と読む（去 qù、雨 yǔ）。",
        "items": [
            {"id": "u-v-1", "hanzi": "去年", "pinyin": "qùnián", "ja": "去年", "focus": "q の後ろの u は ü"},
            {"id": "u-v-2", "hanzi": "区别", "pinyin": "qūbié", "ja": "区別", "focus": "ü（1 声）"},
            {"id": "u-v-3", "hanzi": "下雨", "pinyin": "xiàyǔ", "ja": "雨が降る", "focus": "yu は ü"},
            {"id": "u-v-4", "hanzi": "音乐", "pinyin": "yīnyuè", "ja": "音楽", "focus": "yue は üe"},
            {"id": "u-v-5", "hanzi": "图书", "pinyin": "túshū", "ja": "図書", "focus": "u（唇を丸め舌は奥）"},
            {"id": "u-v-6", "hanzi": "努力", "pinyin": "nǔlì", "ja": "努力する", "focus": "u"},
        ],
    },
    {
        "id": "n-ng", "title": "韻尾 -n と -ng", "target": "-n ／ -ng",
        "desc": "-n は最後に舌先を上の歯ぐきに付けて止める（「案内」のン）。"
                "-ng は舌の奥を持ち上げて口の奥で止め、舌先はどこにも付けない（「案外」のン）。",
        "items": [
            {"id": "n-ng-1", "hanzi": "心情", "pinyin": "xīnqíng", "ja": "気持ち", "focus": "-in → -ing"},
            {"id": "n-ng-2", "hanzi": "声音", "pinyin": "shēngyīn", "ja": "声・音", "focus": "-eng → -in"},
            {"id": "n-ng-3", "hanzi": "人生", "pinyin": "rénshēng", "ja": "人生", "focus": "-en → -eng"},
            {"id": "n-ng-4", "hanzi": "精神", "pinyin": "jīngshén", "ja": "元気・精神", "focus": "-ing → -en"},
            {"id": "n-ng-5", "hanzi": "很忙", "pinyin": "hěn máng", "ja": "とても忙しい", "focus": "-en → -ang"},
            {"id": "n-ng-6", "hanzi": "风景", "pinyin": "fēngjǐng", "ja": "風景", "focus": "-eng → -ing"},
        ],
    },
    {
        "id": "jqx", "title": "j・q・x", "target": "j ／ q ／ x",
        "desc": "舌の前の面を上あごの前の方に近づける。j は息を弱く（無気）、q は j の形で息を強く（有気）、"
                "x は舌を付けずに隙間から息を出す。日本語の「チ」「シ」より口を横に引く。",
        "items": [
            {"id": "jqx-1", "hanzi": "机场", "pinyin": "jīchǎng", "ja": "空港", "focus": "j（無気）"},
            {"id": "jqx-2", "hanzi": "汽车", "pinyin": "qìchē", "ja": "自動車", "focus": "q（有気）"},
            {"id": "jqx-3", "hanzi": "学习", "pinyin": "xuéxí", "ja": "勉強する", "focus": "x が 2 回"},
            {"id": "jqx-4", "hanzi": "星期", "pinyin": "xīngqī", "ja": "週・曜日", "focus": "x → q"},
            {"id": "jqx-5", "hanzi": "前天", "pinyin": "qiántiān", "ja": "おととい", "focus": "q"},
            {"id": "jqx-6", "hanzi": "新鲜", "pinyin": "xīnxiān", "ja": "新鮮だ", "focus": "x が 2 回"},
        ],
    },
    {
        "id": "tone-1", "title": "声調 1: 同じ音節を声調だけ変えて", "target": "yān ／ yán ／ yǎn ／ yàn、shū ／ shù",
        "desc": "1 声は高く平らに、2 声は低めから一気に上げ、3 声は低く抑え、4 声は高いところから一気に下げる。"
                "1 音節目（yan・shu）の声調の違いに集中する。音節が同じでも声調で意味が変わる。",
        # 1 音節だけのお題（妈・麻・马・骂）は採点はできるが、声調の判定が短すぎて不安定（お手本の TTS 自身でも
        # 1 声が 3 声と判定される）ため、対象の音節を 1 音節目に置いた 2 音節語にしている
        "items": [
            {"id": "tone-1-1", "hanzi": "烟台", "pinyin": "Yāntái", "ja": "煙台（地名）", "focus": "yān（1 声）"},
            {"id": "tone-1-2", "hanzi": "研究", "pinyin": "yánjiū", "ja": "研究", "focus": "yán（2 声）"},
            {"id": "tone-1-3", "hanzi": "眼镜", "pinyin": "yǎnjìng", "ja": "めがね", "focus": "yǎn（3 声・半三声）"},
            {"id": "tone-1-4", "hanzi": "宴会", "pinyin": "yànhuì", "ja": "宴会", "focus": "yàn（4 声）"},
            {"id": "tone-1-5", "hanzi": "书本", "pinyin": "shūběn", "ja": "本", "focus": "shū（1 声）"},
            {"id": "tone-1-6", "hanzi": "数学", "pinyin": "shùxué", "ja": "数学", "focus": "shù（4 声）"},
        ],
    },
    {
        "id": "tone-2", "title": "声調 2: 2 音節の声調ペア", "target": "1-1 ／ 1-2 ／ 2-3 ／ 3-3 ／ 3-4 ／ 4-4",
        "desc": "2 音節では 1 音節目の声調を最後まで言い切ってから次へ。3 声が続くと前の 3 声は 2 声に変わる（你好 → ní hǎo）。"
                "3 声の後ろに別の声調が来るときは低く抑えるだけ（半三声）。",
        "items": [
            {"id": "tone-2-1", "hanzi": "飞机", "pinyin": "fēijī", "ja": "飛行機", "focus": "1 声 + 1 声"},
            {"id": "tone-2-2", "hanzi": "中文", "pinyin": "Zhōngwén", "ja": "中国語", "focus": "1 声 + 2 声"},
            {"id": "tone-2-3", "hanzi": "没有", "pinyin": "méiyǒu", "ja": "ない", "focus": "2 声 + 3 声"},
            {"id": "tone-2-4", "hanzi": "你好", "pinyin": "nǐ hǎo", "ja": "こんにちは", "focus": "3 声 + 3 声（前が 2 声に）"},
            {"id": "tone-2-5", "hanzi": "好看", "pinyin": "hǎokàn", "ja": "きれいだ", "focus": "3 声（半三声）+ 4 声"},
            {"id": "tone-2-6", "hanzi": "现在", "pinyin": "xiànzài", "ja": "いま", "focus": "4 声 + 4 声"},
        ],
    },
]

ITEMS: dict[str, dict] = {it["id"]: {**it, "lesson": ls["id"]} for ls in LESSONS for it in ls["items"]}


def _plain(s: str) -> str:
    return s.lower().replace(" ", "").replace("'", "")


def verify() -> list[str]:
    """手書きのピンインと pypinyin（採点側が期待する読み）の不一致を返す。空なら整合。"""
    from pypinyin import Style, pinyin
    bad = []
    for it in ITEMS.values():
        got = "".join(p[0] for p in pinyin(it["hanzi"], style=Style.TONE))
        if _plain(got) != _plain(it["pinyin"]):
            bad.append(f'{it["id"]} {it["hanzi"]}: {it["pinyin"]} ≠ {got}')
    ids = [ls["id"] for ls in LESSONS]
    if len(set(ids)) != len(ids) or len(ITEMS) != sum(len(ls["items"]) for ls in LESSONS):
        bad.append("レッスンまたは語の id が重複しています")
    return bad
