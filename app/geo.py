"""Place names — used to keep foreign photos/news out of Indian stories (and to spot junk topics)."""
import re
import unicodedata

INDIA = set("""india indian bharat delhi mumbai bombay kolkata calcutta chennai madras bengaluru bangalore hyderabad
pune ahmedabad surat jaipur lucknow kanpur nagpur indore bhopal patna ranchi raipur bhubaneswar guwahati shillong
chandigarh amritsar ludhiana shimla dehradun srinagar jammu leh goa panaji kochi cochin thiruvananthapuram trivandrum
kozhikode mysuru mysore mangaluru visakhapatnam vijayawada coimbatore madurai varanasi prayagraj allahabad agra
noida gurugram gurgaon ghaziabad faridabad meerut mathura ayodhya haridwar rishikesh udaipur jodhpur ajmer kota
gwalior jabalpur nashik aurangabad thane navi muzaffarpur gaya bhagalpur dhanbad jamshedpur cuttack siliguri
darjeeling gangtok imphal aizawl kohima itanagar agartala puducherry pondicherry andaman nicobar lakshadweep
uttar pradesh bihar rajasthan maharashtra gujarat karnataka kerala tamil nadu telangana andhra odisha orissa
bengal assam punjab haryana himachal uttarakhand jharkhand chhattisgarh madhya manipur meghalaya mizoram nagaland
sikkim tripura arunachal ladakh kashmir lok sabha rajya vidhan sabha bjp congress isro bcci ipl rbi sebi""".split())

# countries + foreign states/cities that tend to show up in wrong photos / unrelated news
FOREIGN = set("""usa america american united states texas california florida louisiana georgia ohio
michigan illinois chicago brooklyn manhattan boston seattle atlanta houston dallas denver arizona nevada vegas
oregon virginia carolina tennessee kentucky alabama mississippi missouri kansas iowa minnesota wisconsin indiana
pennsylvania philadelphia maryland massachusetts connecticut oklahoma utah idaho montana wyoming alaska hawaii
capitol congressional canada canadian ottawa toronto vancouver quebec mexico brazil argentina chile peru
colombia venezuela cuba uk britain british england london scotland wales ireland dublin france french paris
germany german berlin munich spain spanish madrid barcelona italy italian rome milan portugal lisbon netherlands
dutch amsterdam hague belgium brussels switzerland swiss geneva zurich austria vienna sweden swedish stockholm
riksdag riksdagshuset norway norwegian oslo denmark danish copenhagen finland finnish helsinki iceland poland polish
warsaw czech prague hungary budapest romania bulgaria greece greek athens turkey turkish ankara istanbul russia
russian moscow ukraine ukrainian kyiv kiev belarus serbia croatia estonia latvia lithuania israel jerusalem iran
tehran iraq baghdad syria saudi riyadh emirates dubai qatar doha kuwait oman egypt cairo nigeria kenya nairobi
ethiopia ghana africa african johannesburg pretoria australia australian sydney melbourne canberra zealand
wellington auckland china chinese beijing shanghai japan japanese tokyo korea korean seoul taiwan taipei
philippines manila indonesia jakarta malaysia kuala singapore thailand bangkok vietnam hanoi myanmar cambodia
pakistan pakistani islamabad lahore karachi bangladesh dhaka nepal kathmandu lanka colombo afghanistan kabul""".split())

MULTI = {"united states", "new york", "new jersey", "los angeles", "san francisco", "white house", "south korea",
         "north korea", "south africa", "new zealand", "sri lanka", "hong kong", "saudi arabia", "united kingdom", "washington dc", "washington, d.c.", "new york city"}


FOREIGN_HI = {"अमेरिका", "अमेरिकी", "लुइसियाना", "लुईसियाना", "स्वीडन", "ब्रिटेन", "लंदन", "चीन", "जापान", "रूस",
              "यूक्रेन", "इज़राइल", "इजराइल", "ईरान", "कनाडा", "ऑस्ट्रेलिया", "फ्रांस", "जर्मनी", "वॉशिंगटन",
              "न्यूयॉर्क", "टेक्सास", "कैलिफ़ोर्निया", "कैलिफोर्निया"}


def norm(text):
    return unicodedata.normalize("NFKC", (text or "")).lower()


def words(text):
    return set(re.findall(r"[a-z]+", norm(text).replace("_", " ")))


def foreign_places(text):
    t = norm(text).replace("_", " ")
    found = words(t) & FOREIGN
    found |= {m for m in MULTI if m in t}
    found |= {m for m in FOREIGN_HI if m in (text or "")}
    return found


def mentions_india(text):
    w = words(text)
    return bool(w & INDIA) or any(x in (text or "") for x in ("भारत", "दिल्ली", "मुंबई", "ज़िला", "जिला", "राज्य"))
