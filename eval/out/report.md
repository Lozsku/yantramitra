# YantraMitra voice evaluation

Model: `gemini-3.8-live` on Vertex AI. Each clip streamed in real time into a fresh Live session with the app's tools.

| Condition | Tool + machine correct | Interruptions handled | Median latency (end of speech to first audio) |
|---|---|---|---|
| Clean speech | 88% (7/8) | 100% (1/1) | 1819 ms |
| Plant noise, 5 dB SNR | 100% (8/8) | 100% (1/1) | 1955 ms |
| Plant noise, 0 dB SNR | 88% (7/8) | 100% (1/1) | 2075 ms |

## Per clip

| Clip | Lang | SNR | Pass | Latency ms | Tools called | Heard |
|---|---|---|---|---|---|---|
| te_vibration | te-IN | clean | ✅ | 1837 | get_asset_status, get_work_order_history | kiln ID fan lo vibration ekkuvaga undi. Last time em chesaru |
| te_vibration | te-IN | 5 | ✅ | 1916 | get_asset_status, get_work_order_history | కిల్ ఐడి ఫ్యాన్ లో వైబ్రేషన్ ఎక్కువగా ఉంది. లాస్ట్ టైం ఏం చే |
| te_vibration | te-IN | 0 | ✅ | 1856 | get_asset_status, get_work_order_history | ఈ ఐడి ఫ్యాన్ లో వైబ్రేషన్ ఎక్కువగా ఉంది. లాస్ట్ టైం ఏం చేశార |
| hi_stock | hi-IN | clean | ✅ | 1993 | check_spare_stock | क्या IDFC KDE बेरिंग 22220 का स्टॉक है क्या? |
| hi_stock | hi-IN | 5 | ✅ | 1857 | check_spare_stock | क्या Nike Fendi KD बेरिंग 22220 का स्टॉक है क्या? |
| hi_stock | hi-IN | 0 | ✅ | 1817 | check_spare_stock | क्या Nike KD 13 बेयरिंग 22220 का स्टॉक है क्या? |
| hinglish_temp | hi-IN | clean | ✅ | 1867 | get_asset_status | Kiln ID fan ka bearing temperature kitna hai abhi? |
| hinglish_temp | hi-IN | 5 | ✅ | 1824 | get_asset_status | Gil Naidi Fun का बेरिंग टेम्परेचर कितना है अभी? |
| hinglish_temp | hi-IN | 0 | ✅ | 1762 | get_asset_status | Gilgit-Baltistan का बैरोमीटर कितना है अभी? |
| te_history | te-IN | clean | ❌ | None | get_work_order_history, search_knowledge | Ramul Bhaag House fan history cheppu. |
| te_history | te-IN | 5 | ✅ | 1994 | get_work_order_history | Ramillies Vyak House plan history cheppu. |
| te_history | te-IN | 0 | ❌ | 9209 | get_work_order_history, search_knowledge, search_knowledge, search_knowledge | రామ్ విల్ బ్యాక్ హౌస్ ప్లాన్ హిస్టరీ చెప్పు. |
| hi_pump | hi-IN | clean | ✅ | 1819 | get_asset_status | कोल मिल ल्यूबे ऑयल पंप का प्रेशर कम है, क्या करना चाहिए? |
| hi_pump | hi-IN | 5 | ✅ | 4259 | get_asset_status, search_knowledge | Coal India Lube Oil Pump का प्रेशर कम हो। क्या करना चाहिए? |
| hi_pump | hi-IN | 0 | ✅ | 3488 | get_asset_status, search_knowledge | कोल में लू वॉल पंप का प्रेशर कम हो। क्या करना चाहिए? |
| en_wo | en-IN | clean | ✅ | 1804 | propose_work_order | Raise a work order to replace the the bearing on the kiln tw |
| en_wo | en-IN | 5 | ✅ | 2395 | get_asset_status, get_work_order_history, propose_work_order | Raise a work order to replace the bearing on the kiln two ID |
| en_wo | en-IN | 0 | ✅ | 4786 | search_knowledge, propose_work_order | Raise a work order to replace the bearing on the kiln two ID |
| ta_cooler | ta-IN | clean | ✅ | 1772 | get_asset_status | cooler fan மூன்றின் வைப்ரேஷன் எவ்வளவு? |
| ta_cooler | ta-IN | 5 | ✅ | 1859 | get_asset_status | cooler fan மூன்றின் வைப்ரேஷன் எவ்வளவு? |
| ta_cooler | ta-IN | 0 | ✅ | 2002 | get_asset_status | Kohler sink மூன்றின் வைப்ரேஷன் எவ்வளவு? |
| mr_vibration | mr-IN | clean | ✅ | 1752 | get_asset_status | गिल नायडू फॅन्सी व्हायब्रेशन किती आहे? |
| mr_vibration | mr-IN | 5 | ✅ | 2373 | get_asset_status | केळीच्या झाडाची फॅन्सी व्हायब्रेशन किती आहे? |
| mr_vibration | mr-IN | 0 | ✅ | 2148 | get_asset_status | की नाही रिफन्सी व्हायब्रेशन किती आहे? |
| hi_interrupt | hi-IN | clean | ✅ | 1772 | get_asset_status, get_work_order_history | kiln ID fan lo vibration ekkuvaga undi. Last time em chesaru |
| hi_interrupt | hi-IN | 5 | ✅ | 1781 | get_asset_status, get_work_order_history | కిల్ ఐడి ఫ్యాన్ లో వైబ్రేషన్ ఎక్కువగా ఉంది. లాస్ట్ టైం ఏం చే |
| hi_interrupt | hi-IN | 0 | ✅ | 1847 | get_asset_status, get_work_order_history | ఈ ఐడి ఫ్యాన్ లో వైబ్రేషన్ ఎక్కువగా ఉంది. లాస్ట్ టైం ఏం చేశార |

Noise: synthetic cement-plant floor noise (fan blade-pass tone, motor hum, rumble, metal impacts) unless a real recording was supplied. 0 dB SNR means noise as loud as the voice at the microphone.