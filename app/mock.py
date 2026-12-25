"""Offline fake writer so the whole pipeline can be tested without an API key (MOCK_LLM=1)."""
import re


def mock_article(prompt: str) -> str:
    if "Which photos fit this story" in prompt:
        return "1, 2"
    if "exact English Wikipedia article titles" in prompt:
        return "Washington Sundar"
    if "=== Draft ===" in prompt:
        return "OK"
    if "List every useful fact" in prompt:
        return "- Officials gave a detail about the event [Example Times]\n" * 12
    import os, time
    time.sleep(float(os.getenv("MOCK_DELAY", "0.4")) * 5)
    topic = re.search(r"Trending search topic: (.+)", prompt).group(1).strip()
    if "in Hinglish" in prompt:
        para = (f"{topic} aaj kaafi search ho raha hai. Is article mein hum simple bhasha mein samjhenge ki mamla kya hai, "
                f"ye trend kyun kar raha hai aur aage kya ho sakta hai. Ye test paragraph sirf automation check karne ke liye hai. ")
    elif "in English" in prompt:
        para = (f"{topic} is trending today. In this article we explain in simple words what happened, why it is trending "
                f"and what could happen next. This test paragraph only exists to check the automation. ")
    else:
        para = None
    para = para or (f"{topic} को लेकर आज लोग काफ़ी सर्च कर रहे हैं। इस लेख में हम आसान भाषा में समझेंगे कि मामला क्या है, "
            f"यह क्यों ट्रेंड कर रहा है और आगे क्या हो सकता है। यह टेस्ट पैराग्राफ़ सिर्फ़ ऑटोमेशन जाँचने के लिए है। ")
    sections = "\n\n".join(f"## {h}\n\n{para * 4}\n\n### ज़रूरी बात\n\n{para * 2}"
                           for h in [f"{topic} क्या है", "पूरा मामला", f"{topic} पर ताज़ा जानकारी", f"{topic} की तारीख़ें"])
    table = "| बिंदु | जानकारी |\n|---|---|\n| विषय | " + topic + " |\n| स्थिति | ट्रेंडिंग |"
    return f"""@@TITLE@@
{topic}: पूरी जानकारी, क्यों हो रहा है ट्रेंड
@@SLUG@@
{topic} latest update explained
@@META@@
{topic} आज क्यों ट्रेंड कर रहा है? जानिए पूरा मामला, ज़रूरी तथ्य, बैकग्राउंड और आगे क्या होगा — आसान हिंदी में पूरी जानकारी यहाँ पढ़ें।
@@KEYWORD@@
{topic}
@@TAGS@@
{topic}, {topic} news, {topic} latest, {topic} kya hai
@@CATEGORY@@
news
@@ENTITIES@@
{topic}
@@IMAGES@@
city street rain | बारिश वाली सड़क
newspaper on table | अख़बार
crowd watching screen | लोग स्क्रीन देखते हुए
@@EXCERPT@@
{topic} आज गूगल पर ट्रेंड कर रहा है। जानिए पूरा मामला आसान भाषा में।
@@BODY@@
{para * 2}

**मुख्य बातें**

- पहली ज़रूरी बात
- दूसरी ज़रूरी बात
- तीसरी ज़रूरी बात

{sections}

{table}

## अब किसका इंतज़ार

{para}
@@FAQ@@
Q: {topic} क्यों ट्रेंड कर रहा है?
A: क्योंकि आज इससे जुड़ी बड़ी खबर आई है। लोग इसके बारे में जानना चाहते हैं।
Q: {topic} से जुड़ी आधिकारिक जानकारी कहाँ मिलेगी?
A: आधिकारिक वेबसाइट और भरोसेमंद न्यूज़ सोर्स पर।
Q: आगे क्या होगा?
A: अभी आधिकारिक पुष्टि का इंतज़ार है।
Q: क्या यह खबर सही है?
A: हमने कई सोर्स से जाँच कर जानकारी दी है।
@@END@@"""
