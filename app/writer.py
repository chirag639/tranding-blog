"""Turns research into an SEO article, then checks quality before it can be published."""
import re

from . import llm
from .common import ascii_slug, log, word_count

LANGS = ["en", "hi", "hinglish"]
LANG_NAME = {
    "hi": "Hindi in Devanagari script — simple everyday Hindi; keep English names/terms people search (IPL, ODI, iPhone, OTT) in English",
    "en": "English — simple Indian English for an Indian audience",
    "hinglish": ("Hinglish — Hindi language written in Roman/English letters, exactly how Indians type on their phones "
                 "(e.g. 'India ne pehla ODI jeet liya, jaaniye playing 11 aur pitch report'). Do NOT use Devanagari script. "
                 "Mix common English words naturally"),
}
SEO_MULTI = """SEO keywords (very important — Indians search the same thing in 3 ways):
- In @@TAGS@@ give 6-8 search phrases mixing all 3 ways people type: English ("ind vs sl 1st odi playing 11"),
  Hinglish ("ind vs sl match kab hai"), Hindi ("भारत बनाम श्रीलंका मैच"). Lowercase for English/Hinglish.
- The title must contain the main searched English/brand keyword (e.g. "IND vs SL", "PM Kisan", "iPhone 18") even in Hindi/Hinglish articles.
- Phrase the FAQ questions the way people actually type them in this article's language ("kab", "kaise", "kitna", "kya hai").
- The @@SLUG@@ is always English ASCII words."""

SYSTEM = """You are the senior editor of a fast, trustworthy news-explainer blog.
You write original, people-first articles that fully answer what a searcher wants to know about a trending topic.
Hard rules:
- Use ONLY facts present in the research notes. Never invent numbers, quotes, dates, scores, prices or names.
  If something is unconfirmed, say so plainly (e.g. "not officially confirmed yet" in the article's language).
- Cover ONE story. If the notes mix unrelated events that only share a word (e.g. a US election "district" and
  Indian district news), write only about the single event most relevant to Indian readers and ignore the rest.
- Records, "first time", "Nth win", rankings, schedules, venues, times and playing XIs must appear in the notes.
  If not, leave them out. Label predictions clearly as predictions and never state them as fact.
- Prefer official sources (board/ministry/company sites) and well-known news outlets over social media posts.
- Do not copy sentences from the sources. Rewrite everything in your own words and add explanation/context.
- No clickbait, no fake urgency, no medical/financial advice, no hate, no gossip about private people.
- Never mention that you are an AI or refer to "research notes" / "sources provided" in the article.
- Follow the output format exactly."""

FORMAT = """Output format (keep the @@ markers exactly, nothing before the first marker):
@@TITLE@@
<SEO title, max 55 characters, focus keyword near the start, no clickbait>
@@SLUG@@
<english-ascii-url-slug, 3-7 words, lowercase, hyphens>
@@META@@
<meta description, 140-155 characters, includes focus keyword, tells the reader what they get>
@@KEYWORD@@
<the main search phrase people are typing for this topic>
@@TAGS@@
<5-8 related search phrases, comma separated>
@@CATEGORY@@
<exactly one of: {categories}>
@@ENTITIES@@
<2-4 lines: the exact English Wikipedia article title of each main person, team, organisation, place, event or product
this story is about, most important first (e.g. "Shadab Khan", "Melbourne Stars", "Big Bash League"). Only names that
appear in the notes. Nothing generic.>
@@IMAGES@@
<3 lines, each: english photo search phrase (2-5 words) for a real scene that matches THIS story's subject — e.g. for a
cricket match "cricket stadium crowd night", for an exam result "students checking exam results", for a phone launch
"smartphone in hand" — NEVER a person's name, brand logo or team badge | short alt text in the article language>
@@EXCERPT@@
<2 sentence summary>
@@BODY@@
<article in Markdown — see structure>
@@FAQ@@
Q: <question people actually search>
A: <2-3 sentence direct answer>
(2 to 4 Q/A pairs)
@@END@@"""

STRUCTURE = """How to write (Markdown body, no H1 — the title is the H1). Write like a senior reporter at a good Hindi newspaper:
- LENGTH: as long as the facts allow and no longer — usually {min_words}-700 words. Never pad. A short exact article is good.
- OPENING: 2-3 sentences with the news itself: who, what, when, where, and the key number. No "आजकल", no "this is trending".
- Then a bullet list under "### मुख्य बातें" (English: "### Key points") with 3-5 facts, each with a name, number or date.
- Then 2-4 sections with ## headings. Each heading must state something specific about THIS story, with a name, number or
  detail in it (good: "## 47,295 उम्मीदवार पास, अब मेडिकल जाँच"). Forbidden headings: निष्कर्ष, पृष्ठभूमि और संदर्भ, क्यों महत्वपूर्ण है,
  प्रतिक्रियाएँ और आँकड़े, पाठकों के लिए क्या मतलब है, आगे क्या होगा, Conclusion, Background, Why it matters.
- PARAGRAPHS: 2-3 short sentences, one idea each. Active voice. Simple everyday words, correct grammar and gender.
- ATTRIBUTION: name the outlet or official inside the sentence for claims, quotes and disputed facts
  ("Deccan Herald के मुताबिक", "ONGC ने शेयर बाज़ार को बताया"). At most 2 short quotes, only if they are in the notes word for word.
- When outlets disagree or something is not known, say exactly that. This is useful to readers.
- FORMAT BY STORY: exam/scheme/how-to -> numbered steps and a dates/eligibility table; match -> score table; prices -> table with
  the date; several films/phones/items -> one section or row per item; dispute/statement -> who said what, in order.
  A table only when the notes contain at least 3 comparable rows.
- END on the last useful fact (next date, what is still awaited). No summary, no moral, no advice to follow the news.
- Do not guess the future, public mood, or effects ("हो सकता है", "उम्मीद है", "तेज़ बहस छिड़ गई") unless a named source says so.
FAQ: 2-4 questions people really search whose answers add something not already obvious from the opening. Not inside BODY."""


FACTS_SYSTEM = """You are a careful news researcher. You extract facts from reports. You never add anything from your own memory."""

FACTS_PROMPT = """Topic: {topic}
Story: {focus}
Today: {today}

{texts}

List every useful fact about THIS story as short bullet lines in English, most important first (15 to 35 lines).
Ignore anything about other stories. Format of each line:
- <fact with exact names, numbers, dates, places> [outlet name]
Rules: copy numbers, dates and names exactly. Put direct quotes in quotation marks with the speaker, exactly as printed.
If outlets disagree, write both versions with their outlets. End with one line "NOT KNOWN: ..." for important things no report gives."""

CHECK_SYSTEM = """You are a strict fact-checker at a newspaper. You compare a draft with the notes. You do not rewrite."""

CHECK_PROMPT = """=== Notes (the only allowed source) ===
{notes}

=== Draft ===
{draft}

Find sentences in the draft that contain a name, number, date, quote, result, cause or event which the notes do NOT support, or
that predict or guess without a named source. Ignore style, translation, spelling and harmless common knowledge.
{hint}
Answer with one line per problem, nothing else:
PROBLEM: <the exact sentence or table row or bullet copied from the draft> || <why, max 12 words>
If everything is supported, answer only: OK"""


def build_prompt(r: dict, cfg: dict, today: str, feedback: str = "") -> str:
    lines = [f"Today's date: {today}", f"Trending search topic: {r['topic']}"]
    if r.get("focus"):
        lines.append(f"The trend is about THIS story (Google Trends' own headline): {r['focus']}\n"
                     "Write only about this story. Ignore any coverage below that is about a different event, "
                     "place or country — never mix two stories in one article.")
    if r.get("traffic"):
        lines.append(f"Approx. searches in last 24h ({cfg['geo']}): {r['traffic']:,}+")
    lines.append("\n=== Latest news coverage (headline | source | snippet) ===")
    for n in r["news"][:8]:
        lines.append(f"- {n['title']} | {n.get('source', '')} | {n.get('snippet', '')[:200]}")
    if r.get("facts"):
        lines.append(f"\n=== Checked facts from the full reports (your main source) ===\n{r['facts']}")
    else:
        for t in r["full_texts"][:3]:
            lines.append(f"\n=== Full article: {t['title']} ({t['source']}) ===\n{t['text'][:2200]}")
    if r.get("background"):
        lines.append(f"\n=== Background (encyclopedia) ===\n{r['background']}")
    lang = cfg.get("_lang") or cfg.get("language", "hi")
    lines.append(f"\nWrite the article in {LANG_NAME.get(lang, lang)}. Every section, FAQ and the title must be in this language/script.")
    lines.append(SEO_MULTI)
    lines.append(STRUCTURE.format(min_words=cfg["min_words"]))
    lines.append(FORMAT.format(categories=", ".join(cfg["categories"].keys())))
    if feedback:
        lines.append(f"\nYour previous draft was rejected for: {feedback}. Fix these problems.")
    return "\n".join(lines)


def parse(text: str) -> dict:
    parts = dict(re.findall(r"@@([A-Z]+)@@\s*(.*?)(?=\s*@@[A-Z]+@@|\Z)", text, flags=re.S))
    faq = []
    for q, a in re.findall(r"Q:\s*(.+?)\s*\nA:\s*(.+?)(?=\nQ:|\Z)", parts.get("FAQ", ""), flags=re.S):
        faq.append({"q": q.strip(), "a": re.sub(r"\s+", " ", a).strip()})
    images = []
    lines = [l for l in parts.get("IMAGES", "").splitlines() if l.strip()]
    if len(lines) == 1 and "," in lines[0].partition("|")[0]:   # model put all phrases on one line
        q, _, alt = lines[0].partition("|")
        lines = [f"{x} | {alt}" for x in q.split(",") if x.strip()]
    for line in lines:
        line = line.strip().lstrip("-*0123456789. ").strip()
        if not line:
            continue
        q, _, alt = line.partition("|")
        q = q.split(",")[0].strip()          # one phrase per search, never a list
        if q:
            images.append([q[:60], alt.strip()[:120]])
    body = parts.get("BODY", "").strip()
    body = re.sub(r"^#\s+.*\n", "", body)  # drop a stray H1
    body = re.sub(r"^[ \t]*\**[ \t]*(opening paragraph|intro(duction)? paragraph)\s*:?\s*\**\s*:?[ \t]*", "", body,
                  flags=re.I | re.M)      # a copied prompt label
    if len(re.findall(r"^##\s", body, flags=re.M)) < 3:
        # some models use ### or a bold line for section headings: turn them into ## sections
        body = re.sub(r"^###\s+", "## ", body, flags=re.M)
        body = re.sub(r"^\*\*([^*\n]{3,90})\*\*:?\s*$", r"## \1", body, flags=re.M)
    return {
        "title": parts.get("TITLE", "").strip().strip('"')[:110],
        "slug": ascii_slug(parts.get("SLUG", "")),
        "description": re.sub(r"\s+", " ", parts.get("META", "")).strip()[:170],
        "keyword": parts.get("KEYWORD", "").strip(),
        "tags": [t.strip() for t in parts.get("TAGS", "").split(",") if t.strip()][:8],
        "category": parts.get("CATEGORY", "").strip().lower(),
        "excerpt": re.sub(r"\s+", " ", parts.get("EXCERPT", "")).strip(),
        "body": body,
        "faq": faq,
        "image_queries": images[:4],
        "entities": [e.strip().strip('"-*• ').strip() for e in parts.get("ENTITIES", "").splitlines()
                     if 2 < len(e.strip().strip('"-*• ')) < 80][:4],
    }


BANNED = ["as an ai", "language model", "i cannot", "research notes", "sources provided", "मैं एक ai",
          "lorem ipsum", "[insert", "{{"]


# "नॉर्थ बरामुरा-? कुआँ", "XX", "TBD": the model left a blank where a fact is missing
BLANKS = re.compile(r"[-\u2010-\u2015]\s?\?(?=\s|\*|$)|\bTBD\b|\bXX+\b|\[[^\]\n]{0,30}(?:नाम|तारीख|name|date|number)[^\]\n]{0,30}\](?!\()", re.M)


DULL_HEADING = re.compile(r"^#{2,3}[ \t]*\**[ \t]*((?:निष्कर्ष|पृष्ठभूमि(?: और संदर्भ)?|क्यों (?:है यह )?(?:खबर )?महत्वपूर्ण|यह क्यों (?:ज़रूरी|महत्वपूर्ण)|"
                          r"प्रतिक्रियाएँ और आँकड़े|पाठकों के लिए|आगे क्या होगा|conclusion|background|why it matters|what it means for readers)"
                          r"[^\n]{0,40})$", re.I | re.M)


def quality_problems(a: dict, cfg: dict) -> list[str]:
    p = []
    wc = word_count(a["body"])
    if wc < cfg["min_words"]:
        p.append(f"too short ({wc} words, need {cfg['min_words']}+)")
    if len(re.findall(r"^##\s", a["body"], flags=re.M)) < 2:
        p.append("needs at least 2 ## sections")
    if len(a["faq"]) < 2:
        p.append("FAQ needs 2-4 Q/A pairs")
    dull = DULL_HEADING.findall(a["body"])
    if dull:
        p.append(f"generic headings or a moral at the end ({', '.join(x.strip() for x in dull[:4])}): use specific headings, "
                 f"drop the conclusion")
    if not a["title"] or len(a["title"]) > 110:
        p.append("missing/too long title")
    if len(a["description"]) < 70:
        p.append("meta description too short")
    blank = BLANKS.search(a["title"] + "\n" + a["body"])
    if blank:
        p.append(f"has a blank left in place of a fact ('{blank.group(0).strip()}'): remove that detail")
    low = (a["body"] + a["title"]).lower()
    for b in BANNED:
        if b in low:
            p.append(f"contains forbidden phrase '{b}'")
    return p


def make_facts(r: dict, today: str) -> str:
    """Step 1: read the full reports and write down only the facts, each with its outlet."""
    texts, left = [], 10000
    for x in r["full_texts"][:4]:
        part = x["text"][: min(3600, left)]
        left -= len(part)
        if len(part) > 300:
            texts.append(f"=== Report by {x['source']}: {x['title']} ===\n{part}")
    if not texts:
        return ""
    out, _ = llm.complete(FACTS_SYSTEM, FACTS_PROMPT.format(topic=r["topic"], focus=r.get("focus") or r["topic"], today=today,
                                                            texts="\n\n".join(texts)), min_len=200)
    return out.strip()[:6000]


def _notes(r):
    """Everything the article may rely on."""
    heads = "\n".join(f"- {n['title']} | {n.get('source', '')} | {n.get('snippet', '')[:160]}" for n in r["news"][:8])
    return f"{r.get('facts') or ''}\n{heads}\n{(r.get('background') or '')[:900]}".strip()


def _numbers(text):
    text = (text or "").translate(str.maketrans("०१२३४५६७८९", "0123456789")).replace(",", "")
    return {x for x in re.findall(r"\d+(?:\.\d+)?", text) if len(x) > 1}


def _draft_text(a):
    faq = "\n".join(f"Q: {f['q']}\nA: {f['a']}" for f in a["faq"])
    return f"{a['title']}\n{a['excerpt']}\n\n{a['body']}\n\n{faq}"


def fact_problems(a: dict, r: dict, today: str) -> list[tuple[str, str]]:
    """Step 3: a second AI call compares the draft with the notes. Returns [(sentence, why)]."""
    notes, draft = _notes(r), _draft_text(a)
    odd = sorted(_numbers(draft) - _numbers(notes + today + str(r.get("traffic", ""))
                                            + " ".join(t["text"] for t in r["full_texts"])))
    hint = f"These numbers are not in the notes, look at them closely: {', '.join(odd[:12])}" if odd else ""
    out, _ = llm.complete(CHECK_SYSTEM, CHECK_PROMPT.format(notes=notes, draft=draft, hint=hint), min_len=1)
    found = []
    for line in re.findall(r"^\W*PROBLEM\W*:\s*(.+)$", out, flags=re.M | re.I):
        s, _, why = line.partition("||")
        found.append((s.strip().strip('"“”'), why.strip() or "not in the notes"))
    return found[:12]


def _plain(s):
    return re.sub(r"[\s*_`#>|\"“”‘’'-]+", "", s or "")


def drop_sentences(a: dict, bad: list[str]) -> list[str]:
    """Remove unsupported sentences from the article. Returns the ones that could not be removed."""
    left = []
    for s in bad:
        key, hit = _plain(s), False
        if len(key) < 12:
            continue
        lines = []
        for line in a["body"].split("\n"):
            if key in _plain(line) or (len(_plain(line)) > 25 and _plain(line) in key):
                if line.lstrip().startswith("#"):
                    lines.append(line)
                    continue
                parts = re.split(r"(?<=[।.!?])\s+", line)
                if len(parts) > 1 and not line.lstrip().startswith(("|", "-", "*")):
                    line = " ".join(p for p in parts if not (_plain(p) and (_plain(p) in key or key in _plain(p))))
                else:
                    line = None
                hit = True
            if line is not None:
                lines.append(line)
        a["body"] = "\n".join(lines)
        n = len(a["faq"])
        a["faq"] = [f for f in a["faq"] if key not in _plain(f["a"]) and _plain(f["a"]) not in key]
        hit = hit or len(a["faq"]) < n
        if not hit:
            left.append(s)
    # a heading whose whole section was removed goes too
    a["body"] = re.sub(r"^#{2,3}[^\n]*\n\s*(?=^#{2}\s|\Z)", "", a["body"], flags=re.M).strip()
    return left


def write_article(r: dict, cfg: dict, today: str, lang: str | None = None) -> dict | None:
    """facts -> draft -> fact-check -> one rewrite -> second check. Anything still unsupported is cut or the article is dropped."""
    if lang:
        cfg = dict(cfg, _lang=lang)
    if "facts" not in r:
        log("  📋 पूरी रिपोर्टों से तथ्य निकाल रहा है…")
        r["facts"] = make_facts(r, today)
    feedback = ""
    for attempt in range(3):
        text, provider = llm.complete(SYSTEM, build_prompt(r, cfg, today, feedback))
        a = parse(text)
        if a["category"] not in cfg["categories"]:
            a["category"] = "news"
        if not a["slug"]:
            a["slug"] = ascii_slug(r["topic"]) or f"trend-{abs(hash(r['topic'])) % 10**6}"
        problems = quality_problems(a, cfg)
        if attempt == 2 and problems and all(x.startswith("too short") for x in problems) \
                and word_count(a["body"]) >= int(cfg["min_words"] * 0.75):
            log(f"  draft {attempt + 1}: {word_count(a['body'])} शब्द — छोटा पर पूरा लेख है, इसलिए पास")
            problems = []
        if problems:
            feedback = "; ".join(problems)
            if any(x.startswith("too short") for x in problems):
                feedback += ". Use more of the checked facts; do not add filler"
            log(f"  draft {attempt + 1} rejected: {feedback}")
            continue
        log("  🔎 तथ्य-जाँच…")
        bad = fact_problems(a, r, today)
        if bad and attempt == 0:
            feedback = "unsupported claims — remove or correct them: " + " / ".join(f"{s[:140]} ({w})" for s, w in bad)
            log(f"  तथ्य-जाँच: {len(bad)} बिना सबूत वाली बातें — दोबारा लिखवा रहा है")
            continue
        if bad:
            left = drop_sentences(a, [s for s, _ in bad])
            log(f"  तथ्य-जाँच: {len(bad) - len(left)} वाक्य हटाए, {len(left)} नहीं हट पाए")
            in_head = [s for s in left if _plain(s) in _plain(a["title"] + a["excerpt"]) or _plain(a["title"]) in _plain(s)]
            if in_head or len(left) > 1 or word_count(a["body"]) < 250:
                feedback = "unsupported claims — remove or correct them: " + " / ".join(s[:140] for s, _ in bad)
                continue
        a["provider"] = provider
        a["word_count"] = word_count(a["body"])
        a["fact_checked"] = True
        return a
    return None
