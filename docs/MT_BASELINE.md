# MT pivot adequacy baseline (Week 6 smoke check)

Generated 2026-12-23 04:41 UTC by `services/ai/mt/bakeoff/compile_baseline.py` from human adequacy ratings (1-5). The ratings and the raw results are local-only files (`ratings.json`, `results.json`, both gitignored); this document is the only part meant to be shared. No reader name is recorded anywhere in that data.

## What this is, and is not

This is the **Week 6 smoke check**: about 20 to 30 sentences (20 rated here), enough to catch a broken pivot. It is **not** the proposal's 50-rendering adequacy sample per language pair (docs/retro/month-1.md, M4). A pass here does not mean the proposal's target is met at that sample size.

## Result

**Overall mean adequacy: 4.35/5 over n=20. Target >= 4.0/5: MET.**

| Language pair | n | Mean adequacy | Against 4.0 |
|---|---|---|---|
| hi-en | 10 | 4.30 | MET |
| te-en | 10 | 4.40 | MET |

| Source type | n | Mean adequacy | Against 4.0 |
|---|---|---|---|
| flores | 20 | 4.35 | MET |
| community | 0 | - | - |

| Language pair / source type | n | Mean adequacy | Against 4.0 |
|---|---|---|---|
| hi-en / flores | 10 | 4.30 | MET |
| hi-en / community | 0 | - | - |
| te-en / flores | 10 | 4.40 | MET |
| te-en / community | 0 | - | - |

Community-sourced sentences (real, informal, human-provided) appear in this document only as the counts and means above, never as text. A group with a small n is close to a single person's single rating; read it as a signal, not a measurement.

## FLORES sentences

FLORES-200 devtest is a public benchmark (CC-BY-SA 4.0), so these are quoted. Rating notes are not reproduced.

| id | language pair | source | translation | rating |
|---|---|---|---|---|
| flores:te-en:0 | te-en | """""""ఇప్పుడు మావద్ద 4 నెలల వయస్సు గల ఎలుకలు ఉన్నాయి, అవి మధుమేహం లేనివి, అవి మధుమేహవ్యాధిగా ఉన్నాయి,"""" అని ఆయన అన్నారు.""" | "" "" "" "Now we have mice that are 4 months old, that are non-diabetic, that are diabetic," "" "he said." "" | 4 |
| flores:te-en:101 | te-en | అయినప్పటికీ, క్షయ వ్యాధి గల సమూహం మొత్తంలో ఇప్పటికీ XDR-TB శాతం తక్కువగా ఉన్నట్లు కనిపిస్తుంది; దక్షిణాఫ్రికాలో ఏ సమయంలోనైనా మొత్తం 330,000 మందిలో 6,000 మందికి సోకింది. | However, the percentage of XDR-TB still appears to be low in the tuberculosis group as a whole; 6,000 out of a total of 330,000 were infected at any given time in South Africa. | 5 |
| flores:te-en:202 | te-en | పురుషుల సిట్టింగ్ సూపర్-జిలో మెక్సికోకు చెందిన ఆర్లీ వెలాస్క్వెజ్ పదిహేనవ స్థానంలో నిలిచాడు. పురుషుల స్టాండింగ్ సూపర్-జిలో న్యూజిలాండ్ ఆడమ్ హాల్ తొమ్మిదో స్థానంలో నిలిచాడు. | Mexico's Arli Velasquez finished fifteenth in the men's sitting Super-G. New Zealand's Adam Hall finished ninth in the men's standing Super-G. | 5 |
| flores:te-en:303 | te-en | పరికరాలకు సంబంధించిన 27 ప్రమాదాల గురించి అవగాహన ఉందని జపాన్ ఆర్థిక, వాణిజ్య, పరిశ్రమల మంత్రిత్వ శాఖ (METI) తెలిపింది. | Japan's Ministry of Economy, Trade and Industry (METI) said it was aware of 27 hazards related to the equipment. | 5 |
| flores:te-en:404 | te-en | ఇది ఎవరు రాశారో ఎవరికీ తెలియనప్పటికీ, దీని గురుంచి చాలా కాలం నుండి తెలుసు, పెద్ద పార్చ్మెంట్ డాక్యుమెంట్‌ను (దీని కొలత 29¾ inches x 24½ inches ఉంటుంది) స్టోర్ చేయడానికి రోల్ చేయబడింది. | Although no one knows who wrote it, it has been known about for a long time, and a large parchment document (measuring 293 inches x 241 ⁄ 2 inches) has been rolled up for storage. | 3 |
| flores:te-en:505 | te-en | ఫెరల్ పిల్లలు విడిచిపెట్టడానికి లేదా పారిపోవడానికి ముందు తీవ్రమైన పిల్లల వేధింపులకు లేదా గాయపడి ఉండవచ్చు. | Feral children may have been subjected to severe child abuse or injury before they left or fled. | 4 |
| flores:te-en:606 | te-en | ఒక ఉదాహరణ బోర్నియోలో సందర్శించడం, ఫోటో తీయడం మరియు ఒరాంగుటాన్లను గురించి తెలుసుకోవడం. | One example is visiting Borneo, photographing, and learning about orangutans. | 4 |
| flores:te-en:707 | te-en | ఆధునిక నగరం కాసాబ్లాంకా 10వ శతాబ్దంలో బెర్బెర్ జాలరులచే స్థాపించబడింది, ఫోనీషియన్లు, రోమన్లు మరియు మెరెనిడ్స్ అన్ఫా అని పిలువబడే వ్యూహాత్మక నౌకాశ్రయంగా ఉపయోగించారు. | The modern city of Casablanca was founded by Berber fishermen in the 10th century, and was used as a strategic port by the Phoenicians, Romans, and Merenids known as Anfa. | 4 |
| flores:te-en:808 | te-en | ప్రజాదరణ పొందిన వాడుకలో సఫారీ అనే పదం, అద్భుతమైన ఆఫ్రికన్ వన్యమృగాలను చూడటానికి, ముఖ్యంగా సవన్నా లో ఓవర్ ల్యాండ్ ప్రయాణాన్ని సూచిస్తుంది. | The term safari, in popular usage, refers to overland travel to see spectacular African wildlife, especially in the savanna. | 5 |
| flores:te-en:909 | te-en | మారుమూల ప్రదేశాల్లో, సెల్ ఫోన్ కవరేజీ లేకుండా, శాటిలైట్ ఫోన్ మాత్రమే మీ ఏకైక ఎంపిక కావొచ్చు. | In remote locations, without cell phone coverage, a satellite phone may be your only option. | 5 |
| flores:hi-en:0 | hi-en | उन्होंने कहा “कि अब हमारे पास 4 महीने उम्र वाले चूहे हैं जिन्हें मधुमेह नहीं है जो मधुमेह के रोगी थे। ” | He said, "We now have 4-month-old mice that are not diabetic who were diabetic." | 4 |
| flores:hi-en:101 | hi-en | हालाँकि, टुबर्क्युलोसिस वाले लोगों के पूरे समूह में एक्सडीआर-टीबी का प्रतिशत अभी भी कम है; दक्षिण अफ़्रीका में किसी भी विशेष समय पर कुल 330,000 लोगों में से 6,000 संक्रमित हैं. | However, the percentage of XDR-TB in the entire group of people with tuberculosis is still low; 6,000 out of a total of 330,000 people are infected at any given time in South Africa. | 5 |
| flores:hi-en:202 | hi-en | पुरुषों के सिटिंग सुपर-जी में मैक्सिको के अर्ली वेलास्केज़ पंद्रहवें स्थान पर रहे. पुरुषों के स्टैंडिंग सुपर-जी में न्यूज़ीलैंड के एडम हॉल नौवें स्थान पर रहे. | Early Velasquez of Mexico finished fifteenth in the men's Sitting Super-G. Adam Hall of New Zealand finished ninth in the men's Standing Super-G. | 5 |
| flores:hi-en:303 | hi-en | जापान के अर्थव्यवस्था, व्यापार और उद्योग मंत्रालय (METI) ने कहा कि उसे उपकरणों से संबंधित 27 दुर्घटनाओं की जानकारी थी. | Japan's Ministry of Economy, Trade and Industry (METI) said it was aware of 27 equipment-related accidents. | 5 |
| flores:hi-en:404 | hi-en | जबकि किसी को नहीं पता कि इसे किसने लिखा है संग्रह करने के लिए बड़े चमड़े के कागज़ के दस्तावेज़ (इसका माप 24½ इंच बटा 29¾ है) को इकठ्ठा किया था. | While no one knows who wrote it, large leather paper documents (measuring 24 1 ⁄ 2 inches by 29 ⁄ 2 inches) were collected for collection. | 3 |
| flores:hi-en:505 | hi-en | यह संभव है की बंदी बच्चों ने छोड़े जाने या भागने से पहले गंभीर बाल दुर्व्यवहार या आघात का सामना करा हो \| | It is possible that the captive children suffered serious child abuse or trauma before being released or fleeing. | 5 |
| flores:hi-en:606 | hi-en | बॉर्नियो में जाना, फोटोग्राफी करना, और औरैंगउटान के बारे में जानना एक उदाहरण है. | An example is visiting Borneo, photographing, and learning about Orangutan. | 4 |
| flores:hi-en:707 | hi-en | आधुनिक शहर कासाब्लांका की स्थापना 10 वीं शताब्दी ईसा पूर्व में बर्बर मछुआरों ने की थी, और इसे फोनेशियन, रोमनों और मेरिनेड्स द्वारा एक रणनीतिक बंदरगाह के रूप में इस्तेमाल किया गया था जिसे अनफा कहा जाता था. | The modern city of Casablanca was founded by barbarian fishermen in the 10th century BC, and was used as a strategic port by the Phoenicians, Romans, and Marinades called Anfa. | 3 |
| flores:hi-en:808 | hi-en | विशेष रूप से सवाना पर बेहतरीन अफ़्रीकी वन्य जीवन को संपूर्ण रूप से देखने के लिए आमतौर पर सफ़ारी शब्द का उपयोग किया जाता है. | The term safari is commonly used to refer to a holistic view of the best African wildlife, especially on the savanna. | 4 |
| flores:hi-en:909 | hi-en | दूरस्थ स्थानों में, सेल फ़ोन कवरेज नहीं होने से, एक सेटेलाइट फ़ोन आपका एकमात्र विकल्प हो सकता है. | In remote locations, with no cell phone coverage, a satellite phone may be your only option. | 5 |

