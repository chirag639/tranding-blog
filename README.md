# 🤖 Agent HQ — ट्रेंडिंग ब्लॉग एजेंट + लाइव डैशबोर्ड

एक ही वेब-ऐप में तीन चीज़ें:

- **ब्लॉग वेबसाइट**: `https://तुम्हारा-ऐप.onrender.com/` (यहीं AdSense लगेगा)
- **डैशबोर्ड**: `/admin`. यहाँ 6 एजेंट लाइव काम करते दिखते हैं। ON/OFF, शेड्यूल, टॉपिक लिस्ट, पोस्ट और AdSense सब यहीं से कंट्रोल होते हैं।
- **24×7 एजेंट**: तुम्हारे शेड्यूल पर अपने-आप ट्रेंडिंग टॉपिक खोजता है, रिसर्च करता है, ब्लॉग लिखता है और पब्लिश करता है।

| एजेंट | काम |
|---|---|
| 🔭 ट्रेंड स्काउट | Google Trends India पर अभी क्या सर्च हो रहा है |
| 🔎 रिसर्चर | Google News, असली आर्टिकल, Wikipedia पढ़ता है |
| ✍️ राइटर | AI (Gemini/Groq/Claude) से SEO ब्लॉग लिखवाता है |
| 🧐 एडिटर | शब्द, सेक्शन, FAQ चेक करता है; कमज़ोर ड्राफ़्ट रिजेक्ट |
| 🚀 पब्लिशर | वेबसाइट पर पोस्ट लाइव करता है |
| 📣 SEO पिंगर | Bing/Yandex को नए पेज बताता है (IndexNow) |

---

## 🚀 Render पर लाइव करना (एक बार, ~20 मिनट)

### 1) फ्री डेटाबेस — MongoDB Atlas
Render फ्री सर्विस की फ़ाइलें रीस्टार्ट होने पर मिट जाती हैं, इसलिए पोस्ट MongoDB में सेव होंगी।

1. https://cloud.mongodb.com → **Create** → **M0 Free** cluster
2. **Database Access** → नया user + password बनाओ
3. **Network Access** → **Add IP Address** → `0.0.0.0/0` (Allow from anywhere)
4. **Connect → Drivers** → connection string कॉपी करो, जैसे:
   `mongodb+srv://user:password@cluster0.xxxx.mongodb.net/trending_blog?retryWrites=true&w=majority`
   (`/trending_blog` डेटाबेस का नाम है, उसे ज़रूर जोड़ना)

### 2) फ्री AI key
- Gemini: https://aistudio.google.com/apikey
- Groq: https://console.groq.com/keys

### 3) Render पर डिप्लॉय
1. https://dashboard.render.com → **New → Blueprint** → GitHub repo `trending-blog` चुनो
2. Render `render.yaml` पढ़कर ये values माँगेगा:

| नाम | क्या डालना है |
|---|---|
| `MONGODB_URI` | ऊपर वाली connection string |
| `ADMIN_PASSWORD` | डैशबोर्ड का पासवर्ड (मज़बूत रखो) |
| `GEMINI_API_KEY` | Gemini key |
| `GROQ_API_KEY` | Groq key |

`SECRET_KEY` और `CRON_KEY` Render खुद बना देगा।
(ऑप्शनल: बाद में **Environment** में `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` भी डाल सकते हो)

3. **Apply** → 3-5 मिनट में लाइव
4. खोलो: `https://trending-blog-xxxx.onrender.com/admin` → पासवर्ड डालो → डैशबोर्ड ✅

### 4) 24×7 जगाए रखो — cron-job.org (फ्री)
Render फ्री सर्विस 15 मिनट तक कोई visit न आए तो सो जाती है। उसे जगाए रखने के लिए:

1. डैशबोर्ड → **साइट और ऐड्स → सिस्टम** में "24×7 जगाए रखने का URL" कॉपी करो
2. https://cron-job.org → फ्री अकाउंट → **Create cronjob** → वो URL डालो → **Every 10 minutes** → Save

यह URL सर्विस को जगाता भी है और शेड्यूल का टाइम आने पर एजेंट भी चला देता है।

> ⚠️ Render का फ्री प्लान पूरे workspace में **750 घंटे/महीना** देता है। एक सर्विस 24×7 चले तो ~744 घंटे लगते हैं।
> अगर उसी Render अकाउंट में तुम्हारी कोई और फ्री सर्विस (जैसे WhatsApp एजेंट) भी चल रही है, तो घंटे बँट जाएँगे और महीने के आखिर में सर्विस रुक सकती है।
> इसका हल: इस ऐप को **Starter ($7/महीना)** पर रखो, या इसके लिए अलग Render अकाउंट बनाओ।

---

## 🎛️ डैशबोर्ड से क्या-क्या कंट्रोल होता है
- **ON/OFF** स्विच: बंद करते ही एजेंट रुक जाता है
- **▶ अभी चलाओ**: जितनी पोस्ट चाहिए (1-10), अभी तुरंत लिखवाओ
- **⏹ रोको**: चल रहा काम मौजूदा टॉपिक के बाद रुक जाता है
- **कंट्रोल** टैब:
  - हर रन में कितनी पोस्ट डलें
  - कितनी देर में एक बार चले (15 मिनट से 1 दिन तक)
  - दिन में ज़्यादा से ज़्यादा कितनी पोस्ट
  - किस समय से किस समय तक चले
  - हर पोस्ट में कम से कम कितने शब्द हों
  - भाषा
  - **अपनी टॉपिक लिस्ट**, और टॉपिक पहले Trends से उठें या पहले तुम्हारी लिस्ट से
  - ब्लॉक किए गए शब्द
- **पोस्ट** टैब: सारी पोस्ट, सर्च, कोई पोस्ट हटाना, पिछले रन
- **साइट और ऐड्स** टैब:
  - साइट का नाम और डोमेन
  - **AdSense Publisher ID** और ऐड स्लॉट
  - Search Console, Bing, Analytics, IndexNow

## 🔎 SEO में पहले से क्या-क्या लगा है
- `sitemap.xml` (हर लेख की फ़ोटो के साथ — Google Images/Discover के लिए), `news-sitemap.xml` (पिछले 48 घंटे), `feed.xml` (RSS, फ़ोटो के साथ)
- हर लेख में NewsArticle + Breadcrumb + FAQ structured data; Google के बताए 16:9, 4:3 और 1:1 साइज़ की फ़ीचर्ड इमेज (`/og/<slug>-1x1.jpg` वगैरह)
- होम पेज पर NewsMediaOrganization (लोगो, एडिटोरियल पॉलिसी, संपर्क, सोशल पेज) — डैशबोर्ड → साइट और ऐड्स → "साइट के अपने सोशल पेज"
- टॉपिक पेज `/topic/<टॉपिक>/` (बड़ी न्यूज़ साइटों जैसे): किसी टॉपिक पर 3+ लेख होने पर ही Google को दिखते हैं
- नई पोस्ट पर Bing/Yandex को IndexNow और Google के WebSub hub को पिंग

## 💰 AdSense
1. अपना डोमेन खरीदो (जैसे `taazatrend.in`) → Render → सर्विस → **Settings → Custom Domains** में जोड़ो और DNS लगाओ
2. डैशबोर्ड → साइट और ऐड्स → **साइट URL** में `https://taazatrend.in` डालो
3. Search Console में साइट जोड़ो (verification कोड डैशबोर्ड में डालो), दोनों sitemaps सबमिट करो
4. 30–50 अच्छी पोस्ट होने के बाद AdSense में apply करो। About, Contact, Privacy, Disclaimer पेज पहले से बने हैं ✅
5. Approve होने पर Publisher ID डैशबोर्ड में डालो। Auto Ads और `ads.txt` अपने-आप लग जाएँगे

---

## 💻 अपने कंप्यूटर पर चलाना
```
pip install -r requirements.txt
python tests/mock_server.py
```
ब्राउज़र में http://127.0.0.1:8000/admin खोलो (पासवर्ड: `admin123`)। यह नकली डेटा से डेमो चलाता है, इसमें API key नहीं चाहिए।

असली एजेंट लोकल चलाने के लिए (Windows cmd):
```
set GEMINI_API_KEY=...
set GROQ_API_KEY=...
set ADMIN_PASSWORD=कुछ-भी
uvicorn app.main:app --port 8000
```
