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
- Use 4-6 FAQ questions phrased the way people actually type them in this article's language ("kab", "kaise", "kitna", "kya hai").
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
(4 to 6 Q/A pairs)
@@END@@"""

STRUCTURE = """Article structure (Markdown, {min_words}+ words, no H1 — the title is the H1):
1. Opening paragraph (2-3 lines) that directly answers "what happened / why is this trending" — include the focus keyword naturally.
2. A short "मुख्य बातें" / "Key highlights" bullet list (4-6 bullets with concrete facts).
3. 4-6 sections with ## headings that cover: full details of what happened, background/context (who/what is this),
   why it matters to readers in India, reactions or numbers (only if in notes), what happens next / important dates.
   Use ### sub-headings where helpful. Use a Markdown table if there is comparable data (schedule, stats, prices, list).
4. A short closing section with a useful takeaway (not "In conclusion").
Write like a helpful human journalist: short paragraphs (2-4 lines), simple words, active voice.
Do not include the FAQ inside BODY — it goes in the FAQ block."""


def build_prompt(r: dict, cfg: dict, today: str, feedback: str = "") -> str:
    lines = [f"Today's date: {today}", f"Trending search topic: {r['topic']}"]
    if r.get("focus"):
        lines.append(f"The trend is about THIS story (Google Trends' own headline): {r['focus']}\n"
                     "Write only about this story. Ignore any coverage below that is about a different event, "
                     "place or country — never mix two stories in one article.")
    if r.get("traffic"):
        lines.append(f"Approx. searches in last 24h ({cfg['geo']}): {r['traffic']:,}+")
    lines.append("\n=== Latest news coverage (headline | source | snippet) ===")
    for n in r["news"][:10]:
        lines.append(f"- {n['title']} | {n.get('source', '')} | {n.get('snippet', '')[:200]}")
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


def quality_problems(a: dict, cfg: dict) -> list[str]:
    p = []
    wc = word_count(a["body"])
    if wc < cfg["min_words"]:
        p.append(f"too short ({wc} words, need {cfg['min_words']}+)")
    if len(re.findall(r"^##\s", a["body"], flags=re.M)) < 3:
        p.append("needs at least 3 ## sections")
    if len(a["faq"]) < 3:
        p.append("FAQ needs 4-6 Q/A pairs")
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


def write_article(r: dict, cfg: dict, today: str, lang: str | None = None) -> dict | None:
    if lang:
        cfg = dict(cfg, _lang=lang)
    feedback = ""
    for attempt in range(2):
        text, provider = llm.complete(SYSTEM, build_prompt(r, cfg, today, feedback))
        a = parse(text)
        if a["category"] not in cfg["categories"]:
            a["category"] = "news"
        if not a["slug"]:
            a["slug"] = ascii_slug(r["topic"]) or f"trend-{abs(hash(r['topic'])) % 10**6}"
        problems = quality_problems(a, cfg)
        # Free AI models on a token budget often stop a little short. On the last try, a complete, well-structured
        # article that reaches 3/4 of the word target is published rather than thrown away.
        if attempt == 1 and problems and all(x.startswith("too short") for x in problems) \
                and word_count(a["body"]) >= int(cfg["min_words"] * 0.75):
            log(f"  draft {attempt + 1}: {word_count(a['body'])} शब्द — लक्ष्य से थोड़ा कम, पर पूरा लेख है, इसलिए पास")
            problems = []
        if not problems:
            a["provider"] = provider
            a["word_count"] = word_count(a["body"])
            return a
        feedback = "; ".join(problems)
        if any(x.startswith("too short") for x in problems):
            feedback += (f". Write at least {cfg['min_words'] + 150} words: add more explanation, background and "
                         f"'what it means for readers' in every section (only facts from the notes)")
        log(f"  draft {attempt + 1} rejected: {feedback}")
    return None
