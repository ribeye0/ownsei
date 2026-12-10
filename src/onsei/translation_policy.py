"""Short, shared dialogue policy; output structure belongs to model adapters."""

POLICY_VERSION = 1
# General vocabulary preferences; project terminology can override each entry.
DEFAULT_GLOSSARY = {
    "おちんちん": "小雞雞",
    "ちんちん": "雞雞",
    "ちんぼ": "肉棒",
    "チンポ": "肉棒",
    "デカチン": "大肉棒",
    "粗チン": "殘念雞雞",
    "まんこ": "小穴",
    "おまんこ": "小穴",
    "マンコ": "小穴",
}
STYLE_INSTRUCTION = (
    "將日語角色台詞譯成適合日式二次元動畫字幕的台灣繁體中文。讓對白像角色當面說出口一樣，自然、順口。"
    "從角色對誰說話、當下是什麼心情，拿捏自稱、稱呼和句尾語氣，保留原文的親疏。"
    "遇到口吃、拉長音、停頓或重複，用中文的節奏表現。"
    "原文省略主語時，通常是說話的角色在談自己的動作或感受。若語氣或前後文指向聽者或第三人，就依上下文理解。"
    "中文聽得出是在說誰，就繼續省略主語。"
    "\n原文說得直白，譯文就直白，委婉處也保留分寸。用詞與稱呼以使用者的術語和備註為優先。"
    "忠於原意與人物關係，直接對話維持角色口吻，不改寫成第三人稱旁白。"
    "字幕句尾不加句號或逗號，保留問號、驚嘆號與必要的省略號。"
)
HONORIFICS = (
    "使用者術語表優先；沒有指定時，人名後ちゃん保留醬、くん保留君，親屬稱呼自然翻譯。"
    "先輩依場景使用合適稱呼，不將くん自行升格成學長。"
)
SIMPLIFIED_STYLE_INSTRUCTION = (
    "将日语角色台词译成适合日式二次元动画字幕的简体中文。让对白像角色当面说出来一样，自然、顺口。"
    "根据角色在跟谁说话、当下是什么心情，把握自称、称呼和句尾语气，保留原文的礼貌与亲疏。"
    "遇到结巴、拖长音、停顿或重复，用中文的节奏表现。"
    "原文省略主语时，通常是说话的角色在谈自己的动作或感受。如果语气或上下文指向听者或第三人，就按上下文理解。"
    "中文里听得出说的是谁，就继续省略主语。"
    "\n原文说得直白，译文就直白，委婉处也保留分寸。用词与称呼以用户的术语和备注为先。"
    "忠于原意和人物关系，直接对话保留角色口吻，不改写成第三人称旁白。"
    "字幕句尾不加句号或逗号，保留问号、感叹号和必要的省略号。"
)


ENGLISH_STYLE_INSTRUCTION = (
    "Translate Japanese dialogue into natural spoken English for anime and audio-drama subtitles. "
    "Keep the speaker addressing the listener. Use context to resolve omitted subjects and shifts "
    "of speaker. Match the original intimacy, emotion, and degree of explicitness. Use contractions "
    "and pauses where they sound natural. Keep names consistent and meaningful honorifics such as "
    "-chan or -kun when spoken. Follow the user's terms and notes. Omit ordinary final periods and "
    "commas. Keep questions, exclamations, ellipses, and periods that belong to abbreviations."
)
