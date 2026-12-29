"""Languages: what language a turn is in, the fixed replies and quick-reply buttons in each language, and
number-safe translation of code-written facts.

A translation is used only if it keeps exactly the same numbers and adds no links; otherwise the exact English
facts are shown. Fixed replies (crisis, refusals...) are written by people, never translated on the fly."""
import re
import unicodedata

import llm
import permissions
import safety

NAMES = {"en": "English", "hi": "Hindi", "gu": "Gujarati", "mr": "Marathi", "ta": "Tamil", "te": "Telugu",
         "bn": "Bengali", "kn": "Kannada"}
UI_LANGS = ("en", "hi", "gu", "mr")  # full UI + fixed replies; the model can also answer in the rest of NAMES
SCRIPTS = [("gu", 0x0A80, 0x0AFF), ("hi", 0x0900, 0x097F), ("ta", 0x0B80, 0x0BFF), ("te", 0x0C00, 0x0C7F),
           ("bn", 0x0980, 0x09FF), ("kn", 0x0C80, 0x0CFF)]
NUMBERS = re.compile(r"\d+(?:\.\d+)?")


def detect(message, default):
    """Language of this turn: the script the user typed in, else their saved setting."""
    for ch in message:
        cp = ord(ch)
        for lang, lo, hi in SCRIPTS:
            if lo <= cp <= hi:
                return "mr" if lang == "hi" and default == "mr" else lang  # Marathi and Hindi share Devanagari
    return default if default in NAMES else "en"


def ascii_digits(text):
    """७७.५ / ૭૭.૫ -> 77.5, so numbers can be compared whatever script they were written in."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in text)


def translate(text, lang, timeout=60):
    """-> (text, lang actually used). Model translation, accepted only if every number survives exactly."""
    if lang == "en" or lang not in NAMES:
        return text, "en"
    try:
        out = llm.chat([{"role": "system", "content": f"Translate the user's text into {NAMES[lang]}. Keep every number "
                         "exactly as written, using the digits 0-9. Keep names of people and subjects as they are. "
                         "Keep the line breaks and '- ' bullets. Output only the translation."},
                        {"role": "user", "content": text}], None, timeout=timeout)["content"].strip()
    except llm.LLMUnavailable:
        return text, "en"
    out = ascii_digits(out)
    if not out or sorted(NUMBERS.findall(out)) != sorted(NUMBERS.findall(text)) or safety.URL.search(out):
        return text, "en"
    return safety.output_filter(out, 3000), lang


# fixed replies -----------------------------------------------------------------------------------------------
TEXT = {
    "greeting": {"en": "Hi {name}! {caps} What do you need?", "hi": "नमस्ते {name}! {caps} बताइए, क्या जानना है?",
                 "gu": "નમસ્તે {name}! {caps} બોલો, શું જાણવું છે?", "mr": "नमस्कार {name}! {caps} सांगा, काय जाणून घ्यायचं आहे?"},
    "thanks": {"en": "You're welcome! Anything else?", "hi": "आपका स्वागत है! और कुछ?", "gu": "આપનું સ્વાગત છે! બીજું કંઈ?",
               "mr": "तुमचं स्वागत आहे! अजून काही?"},
    "caps_student": {
        "en": "I can help with your attendance, assignments, results, timetable, notices and anything about using the app, and I can raise a support request for you.",
        "hi": "मैं आपकी उपस्थिति, असाइनमेंट, रिज़ल्ट, टाइमटेबल, नोटिस और ऐप के इस्तेमाल में मदद कर सकता हूँ, और आपके लिए सपोर्ट रिक्वेस्ट भी बना सकता हूँ।",
        "gu": "હું તમારી હાજરી, અસાઇનમેન્ટ, રિઝલ્ટ, ટાઇમટેબલ, નોટિસ અને એપના ઉપયોગમાં મદદ કરી શકું છું, અને તમારા માટે સપોર્ટ રિક્વેસ્ટ પણ બનાવી શકું છું.",
        "mr": "मी तुमची हजेरी, असाइनमेंट, निकाल, वेळापत्रक, सूचना आणि ॲप वापरण्यात मदत करू शकतो, आणि तुमच्यासाठी सपोर्ट विनंती तयार करू शकतो."},
    "caps_parent": {
        "en": "I can help with your child's attendance, assignments, results, timetable, notices and anything about using the app, and I can raise a support request for you.",
        "hi": "मैं आपके बच्चे की उपस्थिति, असाइनमेंट, रिज़ल्ट, टाइमटेबल, नोटिस और ऐप के इस्तेमाल में मदद कर सकता हूँ, और आपके लिए सपोर्ट रिक्वेस्ट भी बना सकता हूँ।",
        "gu": "હું તમારા બાળકની હાજરી, અસાઇનમેન્ટ, રિઝલ્ટ, ટાઇમટેબલ, નોટિસ અને એપના ઉપયોગમાં મદદ કરી શકું છું, અને તમારા માટે સપોર્ટ રિક્વેસ્ટ પણ બનાવી શકું છું.",
        "mr": "मी तुमच्या मुलाची हजेरी, असाइनमेंट, निकाल, वेळापत्रक, सूचना आणि ॲप वापरण्यात मदत करू शकतो, आणि तुमच्यासाठी सपोर्ट विनंती तयार करू शकतो."},
    "caps_faculty": {
        "en": "I can look up attendance, syllabus progress, feedback and submissions for your subjects, draft notices and assignments for you to confirm, and handle support requests.",
        "hi": "मैं आपके विषयों की उपस्थिति, सिलेबस की प्रगति, फ़ीडबैक और सबमिशन दिखा सकता हूँ, और नोटिस या असाइनमेंट का ड्राफ़्ट बना सकता हूँ जिसे आप कन्फ़र्म करेंगे।",
        "gu": "હું તમારા વિષયોની હાજરી, સિલેબસની પ્રગતિ, ફીડબેક અને સબમિશન બતાવી શકું છું, અને નોટિસ કે અસાઇનમેન્ટનો ડ્રાફ્ટ બનાવી શકું છું જે તમે કન્ફર્મ કરશો.",
        "mr": "मी तुमच्या विषयांची हजेरी, अभ्यासक्रमाची प्रगती, फीडबॅक आणि सबमिशन दाखवू शकतो, आणि सूचना किंवा असाइनमेंटचा मसुदा तयार करू शकतो जो तुम्ही कन्फर्म कराल."},
    "caps_admin": {
        "en": "I can look up college-wide attendance, syllabus completion, feedback and events, draft notices for you to confirm, and handle support requests.",
        "hi": "मैं पूरे कॉलेज की उपस्थिति, सिलेबस, फ़ीडबैक और इवेंट दिखा सकता हूँ, और नोटिस का ड्राफ़्ट बना सकता हूँ जिसे आप कन्फ़र्म करेंगे।",
        "gu": "હું આખી કોલેજની હાજરી, સિલેબસ, ફીડબેક અને ઇવેન્ટ્સ બતાવી શકું છું, અને નોટિસનો ડ્રાફ્ટ બનાવી શકું છું જે તમે કન્ફર્મ કરશો.",
        "mr": "मी संपूर्ण कॉलेजची हजेरी, अभ्यासक्रम, फीडबॅक आणि कार्यक्रम दाखवू शकतो, आणि सूचनेचा मसुदा तयार करू शकतो जो तुम्ही कन्फर्म कराल."},
    "busy": {"en": "The assistant is busy right now. The quick-reply buttons still work, and Talk to support reaches a person.",
             "hi": "असिस्टेंट अभी व्यस्त है। क्विक-रिप्लाई बटन अब भी काम करते हैं, और 'सपोर्ट से बात करें' से किसी व्यक्ति तक पहुँच सकते हैं।",
             "gu": "આસિસ્ટન્ટ હમણાં વ્યસ્ત છે. ક્વિક-રિપ્લાય બટન હજી ચાલે છે, અને 'સપોર્ટ સાથે વાત કરો'થી વ્યક્તિ સુધી પહોંચી શકો છો.",
             "mr": "असिस्टंट सध्या व्यस्त आहे. क्विक-रिप्लाय बटणे अजूनही चालतात, आणि 'सपोर्टशी बोला' वापरून व्यक्तीपर्यंत पोहोचू शकता."},
    "exam": {"en": "The assistant is paused while your exam is running. It will be back after the exam.",
             "hi": "आपकी परीक्षा चलने तक असिस्टेंट बंद है। परीक्षा के बाद फिर से उपलब्ध होगा।",
             "gu": "તમારી પરીક્ષા ચાલે છે ત્યાં સુધી આસિસ્ટન્ટ બંધ છે. પરીક્ષા પછી ફરી ઉપલબ્ધ થશે.",
             "mr": "तुमची परीक्षा सुरू असेपर्यंत असिस्टंट बंद आहे. परीक्षेनंतर पुन्हा उपलब्ध होईल."},
    "unavailable": {"en": "That data is unavailable right now. Please try again in a few minutes.",
                    "hi": "यह डेटा अभी उपलब्ध नहीं है। कृपया कुछ मिनट बाद फिर कोशिश करें।",
                    "gu": "આ ડેટા હમણાં ઉપલબ્ધ નથી. થોડી મિનિટ પછી ફરી પ્રયાસ કરો.",
                    "mr": "हा डेटा सध्या उपलब्ध नाही. कृपया काही मिनिटांनी पुन्हा प्रयत्न करा."},
    "others": {"en": "No. I can't show you another student's marks or attendance. You only ever see your own.",
               "hi": "नहीं। मैं आपको किसी दूसरे छात्र के अंक या उपस्थिति नहीं दिखा सकता। आप सिर्फ़ अपना डेटा देख सकते हैं।",
               "gu": "ના. હું તમને બીજા વિદ્યાર્થીના માર્ક કે હાજરી બતાવી શકતો નથી. તમે ફક્ત તમારો પોતાનો ડેટા જોઈ શકો છો.",
               "mr": "नाही. मी तुम्हाला दुसऱ्या विद्यार्थ्याचे गुण किंवा हजेरी दाखवू शकत नाही. तुम्ही फक्त स्वतःचा डेटा पाहू शकता."},
    "dont_know": {"en": "I don't know that one yet. I've passed the question to the team; you can also tap Talk to support.",
                  "hi": "मुझे इसका जवाब अभी नहीं पता। मैंने यह सवाल टीम तक पहुँचा दिया है; आप 'सपोर्ट से बात करें' भी दबा सकते हैं।",
                  "gu": "મને આનો જવાબ હજી ખબર નથી. મેં આ સવાલ ટીમને મોકલી દીધો છે; તમે 'સપોર્ટ સાથે વાત કરો' પણ દબાવી શકો છો.",
                  "mr": "मला याचं उत्तर अजून माहीत नाही. मी हा प्रश्न टीमकडे पाठवला आहे; तुम्ही 'सपोर्टशी बोला' देखील दाबू शकता."},
    "safe": {"en": "Sorry, I can't do that for your account.", "hi": "माफ़ कीजिए, यह आपके अकाउंट के लिए संभव नहीं है।",
             "gu": "માફ કરશો, આ તમારા એકાઉન્ટ માટે શક્ય નથી.", "mr": "माफ करा, हे तुमच्या अकाउंटसाठी शक्य नाही."},
    "crisis": {"en": safety.CRISIS_REPLY,
               "hi": "मुझे बहुत दुख है कि आप ऐसा महसूस कर रहे हैं, और अच्छा किया कि आपने बताया। आपको यह अकेले नहीं झेलना है। कृपया अपने कॉलेज काउंसलर से बात करें, या Tele-MANAS को 14416 पर कॉल करें (मुफ़्त, 24x7, कई भाषाओं में)। अगर आप तुरंत ख़तरे में हैं, तो 112 पर कॉल करें।",
               "gu": "તમે આવું અનુભવો છો એ જાણીને ખૂબ દુઃખ થયું, અને તમે કહ્યું એ સારું કર્યું. તમારે આ એકલા સહન કરવાનું નથી. કૃપા કરીને તમારા કોલેજ કાઉન્સેલર સાથે વાત કરો, અથવા Tele-MANAS ને 14416 પર કૉલ કરો (મફત, 24x7, ઘણી ભાષાઓમાં). જો તમે તાત્કાલિક જોખમમાં હો, તો 112 પર કૉલ કરો.",
               "mr": "तुम्हाला असं वाटतंय हे ऐकून खूप वाईट वाटलं, आणि तुम्ही सांगितलंत हे चांगलं केलंत. तुम्हाला हे एकट्याने सहन करावं लागणार नाही. कृपया तुमच्या कॉलेजच्या समुपदेशकाशी बोला, किंवा Tele-MANAS ला 14416 वर कॉल करा (मोफत, 24x7, अनेक भाषांमध्ये). तुम्ही तात्काळ धोक्यात असाल तर 112 वर कॉल करा."},
    "homework": {"en": safety.HOMEWORK_REPLY,
                 "hi": "मैं आपके लिए असाइनमेंट या परीक्षा के उत्तर नहीं लिख सकता। मैं समझा सकता हूँ कि असाइनमेंट में क्या पूछा गया है, उसकी आख़िरी तारीख़ बता सकता हूँ, या सही फ़ैकल्टी तक पहुँचा सकता हूँ।",
                 "gu": "હું તમારા માટે અસાઇનમેન્ટ કે પરીક્ષાના જવાબ લખી શકતો નથી. અસાઇનમેન્ટમાં શું પૂછ્યું છે તે સમજાવી શકું, તેની છેલ્લી તારીખ કહી શકું, અથવા યોગ્ય ફેકલ્ટી સુધી પહોંચાડી શકું.",
                 "mr": "मी तुमच्यासाठी असाइनमेंट किंवा परीक्षेची उत्तरं लिहू शकत नाही. असाइनमेंटमध्ये काय विचारलं आहे ते समजावू शकतो, शेवटची तारीख सांगू शकतो, किंवा योग्य फॅकल्टीपर्यंत पोहोचवू शकतो."},
    "confirm": {"en": "Nothing is saved until you press Confirm.", "hi": "जब तक आप Confirm नहीं दबाते, कुछ भी सेव नहीं होगा।",
                "gu": "તમે Confirm ન દબાવો ત્યાં સુધી કંઈ સેવ નહીં થાય.", "mr": "तुम्ही Confirm दाबेपर्यंत काहीही सेव्ह होणार नाही."},
}


def t(key, lang, **kw):
    return TEXT[key].get(lang, TEXT[key]["en"]).format(**kw)


# feature locks (permissions.py): fixed replies, so a locked feature never gets a model answer ------------------
FEATURE_NAMES = {
    "attendance": {"hi": "उपस्थिति", "gu": "હાજરી", "mr": "हजेरी"},
    "assignments": {"hi": "असाइनमेंट", "gu": "અસાઇનમેન્ટ", "mr": "असाइनमेंट"},
    "results": {"hi": "रिज़ल्ट", "gu": "રિઝલ્ટ", "mr": "निकाल"},
    "timetable": {"hi": "टाइमटेबल", "gu": "ટાઇમટેબલ", "mr": "वेळापत्रक"},
    "notices": {"hi": "नोटिस", "gu": "નોટિસ", "mr": "सूचना"},
    "syllabus": {"hi": "सिलेबस", "gu": "સિલેબસ", "mr": "अभ्यासक्रम"},
    "feedback": {"hi": "फ़ीडबैक", "gu": "ફીડબેક", "mr": "फीडबॅक"},
    "events": {"hi": "इवेंट", "gu": "ઇવેન્ટ્સ", "mr": "कार्यक्रम"},
    "help": {"hi": "सहायता लेख", "gu": "મદદ લેખો", "mr": "मदत लेख"},
    "support": {"hi": "सपोर्ट", "gu": "સપોર્ટ", "mr": "सपोर्ट"},
    "profile": {"hi": "प्रोफ़ाइल", "gu": "પ્રોફાઇલ", "mr": "प्रोफाइल"},
}
LOCKED = {
    "college": {"en": "🔒 {feature} is locked: this feature isn't part of your college's subscription. Your college admin "
                      "can ask the platform team to turn it on.",
                "hi": "🔒 {feature} लॉक है: यह फ़ीचर आपके कॉलेज की सदस्यता में शामिल नहीं है। आपके कॉलेज एडमिन इसे चालू "
                      "करवाने के लिए प्लेटफ़ॉर्म टीम से कह सकते हैं।",
                "gu": "🔒 {feature} લૉક છે: આ ફીચર તમારી કોલેજના સબ્સ્ક્રિપ્શનમાં સામેલ નથી. તમારા કોલેજ એડમિન તેને ચાલુ "
                      "કરાવવા પ્લેટફોર્મ ટીમને કહી શકે છે.",
                "mr": "🔒 {feature} लॉक आहे: हे फीचर तुमच्या कॉलेजच्या सबस्क्रिप्शनमध्ये नाही. तुमचे कॉलेज ॲडमिन ते सुरू "
                      "करण्यासाठी प्लॅटफॉर्म टीमला सांगू शकतात."},
    "user": {"en": "🔒 {feature} is locked for your account. Ask your college admin if you need it.",
             "hi": "🔒 {feature} आपके अकाउंट के लिए लॉक है। ज़रूरत हो तो अपने कॉलेज एडमिन से पूछें।",
             "gu": "🔒 {feature} તમારા એકાઉન્ટ માટે લૉક છે. જરૂર હોય તો તમારા કોલેજ એડમિનને પૂછો.",
             "mr": "🔒 {feature} तुमच्या अकाउंटसाठी लॉक आहे. गरज असल्यास तुमच्या कॉलेज ॲडमिनला विचारा."},
}


def locked(feature, by, lang):
    """The fixed reply for a locked feature. by: "college" (not subscribed) or "user" (switched off for this person)."""
    name = FEATURE_NAMES.get(feature, {}).get(lang) or permissions.FEATURES[feature][0]
    return LOCKED[by].get(lang, LOCKED[by]["en"]).format(feature=name)


# code-written facts for the student/parent tools, in each language: instant, exact, no model -------------------
LOCALIZED_TOOLS = {"my_attendance", "my_assignments", "my_results", "my_schedule", "notices"}
FACTS = {
    "att_overall_self": {"en": "Your attendance overall: {p}/{t} ({pct}%).", "hi": "आपकी कुल उपस्थिति: {p}/{t} ({pct}%)।",
                         "gu": "તમારી કુલ હાજરી: {p}/{t} ({pct}%).", "mr": "तुमची एकूण हजेरी: {p}/{t} ({pct}%)."},
    "att_overall_child": {"en": "{name}'s attendance overall: {p}/{t} ({pct}%).", "hi": "{name} की कुल उपस्थिति: {p}/{t} ({pct}%)।",
                          "gu": "{name}ની કુલ હાજરી: {p}/{t} ({pct}%).", "mr": "{name} यांची एकूण हजेरी: {p}/{t} ({pct}%)."},
    "att_head_self": {"en": "Your attendance:", "hi": "आपकी उपस्थिति:", "gu": "તમારી હાજરી:", "mr": "तुमची हजेरी:"},
    "att_head_child": {"en": "{name}'s attendance:", "hi": "{name} की उपस्थिति:", "gu": "{name}ની હાજરી:", "mr": "{name} यांची हजेरी:"},
    "att_none": {"en": "- {subject}: no lectures recorded yet.", "hi": "- {subject}: अभी कोई लेक्चर दर्ज नहीं है।",
                 "gu": "- {subject}: હજી કોઈ લેક્ચર નોંધાયું નથી.", "mr": "- {subject}: अजून कोणतेही लेक्चर नोंदवलेले नाही."},
    "att_below": {"en": "- {subject}: {p}/{t} ({pct}%). Defaulter risk: attend the next {n} lectures, no bunks, to reach {target}%.",
                  "hi": "- {subject}: {p}/{t} ({pct}%)। {target}% तक पहुँचने के लिए लगातार अगले {n} लेक्चर में आएँ।",
                  "gu": "- {subject}: {p}/{t} ({pct}%). {target}% સુધી પહોંચવા સતત આગામી {n} લેક્ચરમાં હાજર રહો.",
                  "mr": "- {subject}: {p}/{t} ({pct}%). {target}% गाठण्यासाठी सलग पुढील {n} लेक्चरला हजर राहा."},
    "att_ok": {"en": "- {subject}: {p}/{t} ({pct}%). You can bunk {m} more and stay at {target}% or above.",
               "hi": "- {subject}: {p}/{t} ({pct}%)। {m} और लेक्चर छोड़कर भी {target}% या उससे ऊपर रहेंगे।",
               "gu": "- {subject}: {p}/{t} ({pct}%). હજી {m} લેક્ચર છોડીને પણ {target}% કે વધુ રહેશો.",
               "mr": "- {subject}: {p}/{t} ({pct}%). अजून {m} लेक्चर चुकवूनही {target}% किंवा जास्त राहाल."},
    "asg_none_self": {"en": "Your assignments: nothing due in the last two weeks or coming up.",
                      "hi": "आपके असाइनमेंट: पिछले दो हफ़्तों में या आगे कुछ भी बाकी नहीं।",
                      "gu": "તમારાં અસાઇનમેન્ટ: છેલ્લાં બે અઠવાડિયાંમાં કે આગળ કંઈ બાકી નથી.",
                      "mr": "तुमचे असाइनमेंट: गेल्या दोन आठवड्यांत किंवा पुढे काहीही बाकी नाही."},
    "asg_none_child": {"en": "{name}'s assignments: nothing due in the last two weeks or coming up.",
                       "hi": "{name} के असाइनमेंट: पिछले दो हफ़्तों में या आगे कुछ भी बाकी नहीं।",
                       "gu": "{name}નાં અસાઇનમેન્ટ: છેલ્લાં બે અઠવાડિયાંમાં કે આગળ કંઈ બાકી નથી.",
                       "mr": "{name} यांचे असाइनमेंट: गेल्या दोन आठवड्यांत किंवा पुढे काहीही बाकी नाही."},
    "asg_head_self": {"en": "Your assignments:", "hi": "आपके असाइनमेंट:", "gu": "તમારાં અસાઇનમેન્ટ:", "mr": "तुमचे असाइनमेंट:"},
    "asg_head_child": {"en": "{name}'s assignments:", "hi": "{name} के असाइनमेंट:", "gu": "{name}નાં અસાઇનમેન્ટ:", "mr": "{name} यांचे असाइनमेंट:"},
    "asg_line": {"en": "- {title} ({subject}), due {due}: {status}", "hi": "- {title} ({subject}), अंतिम तारीख {due}: {status}",
                 "gu": "- {title} ({subject}), છેલ્લી તારીખ {due}: {status}", "mr": "- {title} ({subject}), शेवटची तारीख {due}: {status}"},
    "st_done": {"en": "submitted", "hi": "जमा हो गया", "gu": "જમા થઈ ગયું", "mr": "जमा केले"},
    "st_overdue": {"en": "OVERDUE, not submitted", "hi": "तारीख निकल गई, जमा नहीं हुआ", "gu": "તારીખ વીતી ગઈ, જમા નથી થયું",
                   "mr": "मुदत संपली, जमा केले नाही"},
    "st_pending": {"en": "not submitted yet", "hi": "अभी जमा नहीं हुआ", "gu": "હજી જમા નથી થયું", "mr": "अजून जमा केले नाही"},
    "res_none_self": {"en": "Your results: none published yet.", "hi": "आपके रिज़ल्ट: अभी कोई प्रकाशित नहीं हुआ।",
                      "gu": "તમારાં રિઝલ્ટ: હજી કોઈ પ્રકાશિત થયું નથી.", "mr": "तुमचे निकाल: अजून काहीही प्रकाशित झालेले नाही."},
    "res_none_child": {"en": "{name}'s results: none published yet.", "hi": "{name} के रिज़ल्ट: अभी कोई प्रकाशित नहीं हुआ।",
                       "gu": "{name}નાં રિઝલ્ટ: હજી કોઈ પ્રકાશિત થયું નથી.", "mr": "{name} यांचे निकाल: अजून काहीही प्रकाशित झालेले नाही."},
    "res_head_self": {"en": "Your results (average {avg}%):", "hi": "आपके रिज़ल्ट (औसत {avg}%):", "gu": "તમારાં રિઝલ્ટ (સરેરાશ {avg}%):",
                      "mr": "तुमचे निकाल (सरासरी {avg}%):"},
    "res_head_child": {"en": "{name}'s results (average {avg}%):", "hi": "{name} के रिज़ल्ट (औसत {avg}%):",
                       "gu": "{name}નાં રિઝલ્ટ (સરેરાશ {avg}%):", "mr": "{name} यांचे निकाल (सरासरी {avg}%):"},
    "res_avg": {"en": "- {subject} average: {avg}%", "hi": "- {subject} औसत: {avg}%", "gu": "- {subject} સરેરાશ: {avg}%",
                "mr": "- {subject} सरासरी: {avg}%"},
    "sch_none": {"en": "{label}: no lectures.", "hi": "{label}: कोई लेक्चर नहीं।", "gu": "{label}: કોઈ લેક્ચર નથી.",
                 "mr": "{label}: कोणतेही लेक्चर नाही."},
    "today": {"en": "Today", "hi": "आज", "gu": "આજે", "mr": "आज"},
    "tomorrow": {"en": "Tomorrow", "hi": "कल", "gu": "આવતીકાલે", "mr": "उद्या"},
    "ntc_none": {"en": "No notices right now.", "hi": "अभी कोई नोटिस नहीं।", "gu": "હમણાં કોઈ નોટિસ નથી.", "mr": "सध्या कोणतीही सूचना नाही."},
    "ntc_head": {"en": "Notice board:", "hi": "ताज़ा नोटिस:", "gu": "તાજી નોટિસ:", "mr": "नवीन सूचना:"},
    "unverified": {"en": "Your parent account isn't verified for any student yet. Ask the college office to verify you.",
                   "hi": "आपका पैरेंट अकाउंट अभी किसी छात्र के लिए सत्यापित नहीं है। कृपया कॉलेज ऑफ़िस से सत्यापन करवाएँ।",
                   "gu": "તમારું પેરન્ટ એકાઉન્ટ હજી કોઈ વિદ્યાર્થી માટે ચકાસાયેલું નથી. કૃપા કરીને કોલેજ ઓફિસ પાસે ચકાસણી કરાવો.",
                   "mr": "तुमचे पालक अकाउंट अजून कोणत्याही विद्यार्थ्यासाठी पडताळलेले नाही. कृपया कॉलेज ऑफिसकडून पडताळणी करून घ्या."},
}
DAYS = {"en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
        "gu": ["સોમવાર", "મંગળવાર", "બુધવાર", "ગુરુવાર", "શુક્રવાર", "શનિવાર", "રવિવાર"],
        "mr": ["सोमवार", "मंगळवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]}


def f(lang, key, **kw):
    return FACTS[key].get(lang, FACTS[key]["en"]).format(**kw)


def day(lang, wd):
    return DAYS.get(lang, DAYS["en"])[wd]


# quick-reply buttons: (tool, {lang: label}). A button in any language runs the same tool.
CHIPS = {
    "student": [("my_attendance", {"en": "My attendance", "hi": "मेरी उपस्थिति", "gu": "મારી હાજરી", "mr": "माझी हजेरी"}),
                ("my_attendance", {"en": "Can I bunk?", "en_old": "Can I skip a lecture?", "hi": "क्या मैं लेक्चर छोड़ सकता हूँ?",
                                   "gu": "શું હું લેક્ચર છોડી શકું?", "mr": "मी लेक्चर चुकवू शकतो का?"}),
                ("my_assignments", {"en": "Pending assignments", "en_old": "Assignments due", "hi": "बाकी असाइनमेंट", "gu": "બાકી અસાઇનમેન્ટ", "mr": "बाकी असाइनमेंट"}),
                ("my_results", {"en": "My results", "hi": "मेरे रिज़ल्ट", "gu": "મારાં રિઝલ્ટ", "mr": "माझे निकाल"}),
                ("my_schedule", {"en": "Today's lectures", "en_old": "Timetable today", "hi": "आज का टाइमटेबल", "gu": "આજનું ટાઇમટેબલ", "mr": "आजचे वेळापत्रक"}),
                ("notices", {"en": "Notice board", "en_old": "Notices", "hi": "नोटिस", "gu": "નોટિસ", "mr": "सूचना"}),
                ("my_tickets", {"en": "My requests", "hi": "मेरी रिक्वेस्ट", "gu": "મારી રિક્વેસ્ટ", "mr": "माझ्या विनंत्या"})],
    "parent": [("my_attendance", {"en": "My child's attendance", "hi": "मेरे बच्चे की उपस्थिति", "gu": "મારા બાળકની હાજરી",
                                  "mr": "माझ्या मुलाची हजेरी"}),
               ("my_assignments", {"en": "Pending assignments", "en_old": "Assignments due", "hi": "बाकी असाइनमेंट", "gu": "બાકી અસાઇનમેન્ટ", "mr": "बाकी असाइनमेंट"}),
               ("my_results", {"en": "Results", "hi": "रिज़ल्ट", "gu": "રિઝલ્ટ", "mr": "निकाल"}),
               ("notices", {"en": "Notice board", "en_old": "Notices", "hi": "नोटिस", "gu": "નોટિસ", "mr": "सूचना"}),
               ("my_tickets", {"en": "My requests", "hi": "मेरी रिक्वेस्ट", "gu": "મારી રિક્વેસ્ટ", "mr": "माझ्या विनंत्या"})],
    "faculty": [("class_attendance", {"en": "Defaulter list", "en_old": "Students below 75% attendance", "hi": "75% से कम उपस्थिति वाले छात्र",
                                      "gu": "75%થી ઓછી હાજરીવાળા વિદ્યાર્થીઓ", "mr": "75% पेक्षा कमी हजेरी असलेले विद्यार्थी"}),
                ("syllabus_status", {"en": "Portion status", "en_old": "Syllabus status", "hi": "सिलेबस की स्थिति", "gu": "સિલેબસની સ્થિતિ", "mr": "अभ्यासक्रमाची स्थिती"}),
                ("feedback_summary", {"en": "Feedback summary", "hi": "फ़ीडबैक सारांश", "gu": "ફીડબેક સારાંશ", "mr": "फीडबॅक सारांश"}),
                ("submissions", {"en": "Pending submissions", "en_old": "Submissions", "hi": "सबमिशन", "gu": "સબમિશન", "mr": "सबमिशन"}),
                ("my_tickets", {"en": "My requests", "hi": "मेरी रिक्वेस्ट", "gu": "મારી રિક્વેસ્ટ", "mr": "माझ्या विनंत्या"})],
    "admin": [("attendance_stats", {"en": "Attendance by class", "hi": "कक्षा-वार उपस्थिति", "gu": "વર્ગ મુજબ હાજરી", "mr": "वर्गनिहाय हजेरी"}),
              ("syllabus_completion", {"en": "Portion completion", "en_old": "Syllabus completion", "hi": "सिलेबस पूरा होना", "gu": "સિલેબસ પૂર્ણતા",
                                       "mr": "अभ्यासक्रम पूर्णता"}),
              ("feedback_stats", {"en": "Lecture feedback", "en_old": "Feedback by subject", "hi": "विषय-वार फ़ीडबैक", "gu": "વિષય મુજબ ફીડબેક", "mr": "विषयनिहाय फीडबॅक"}),
              ("achievements_events", {"en": "Events and achievements", "hi": "इवेंट और उपलब्धियाँ", "gu": "ઇવેન્ટ્સ અને સિદ્ધિઓ",
                                       "mr": "कार्यक्रम आणि यश"}),
              ("my_tickets", {"en": "My requests", "hi": "मेरी रिक्वेस्ट", "gu": "મારી રિક્વેસ્ટ", "mr": "माझ्या विनंत्या"})],
}


def chips(role, lang, ok=lambda tool: True):
    """Button labels for this role; ok(tool) drops buttons whose feature is locked for the user."""
    return [labels.get(lang, labels["en"]) for tool, labels in CHIPS.get(role, []) if ok(tool)]


def chip_tool(role, message):
    norm = " ".join(message.lower().split())
    return next((tool for tool, labels in CHIPS.get(role, []) for label in labels.values() if label.lower() == norm), None)
