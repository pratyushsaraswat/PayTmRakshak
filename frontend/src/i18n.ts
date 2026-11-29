import type { Lang } from "./types";

const en = {
  appName: "Paytm Rakshak", tagline: "Your UPI safety helper",
  homeFraud: "I was cheated", homeFraudSub: "Someone took my money. Help me report and recover it.",
  homePay: "Payment stuck or charged twice", homePaySub: "Money was deducted but the payment failed or was repeated.",
  homeCheck: "Check before I pay", homeCheckSub: "Is this UPI ID, message or shop safe?",
  chat: "Help", evidence: "Evidence", complaints: "Complaints", tracker: "Tracker", audit: "Audit",
  send: "Send", typeHere: "Type or speak what happened…", mic: "Speak", listening: "Listening…",
  upload: "Upload payment screenshot", manual: "Enter details by hand", confirm: "Confirm these values",
  approve: "Approve", filed: "I filed it", reference: "Reference / acknowledgement number", copy: "Copy", pdf: "PDF",
  call1930: "Call 1930 now", talkPerson: "Talk to a person", refundArrived: "My refund arrived", caseResolved: "Mark case resolved",
  check: "Check", upiId: "UPI ID", message: "Message you received", shop: "Shop name (optional)",
  sandbox: "Sandbox", back: "Back", notChecked: "Not checked", language: "Language",
  loading: "Working…", newCase: "Start a new case",
  evConfirmed: "Screenshot confirmed ✓",
  continuePay: "Uploaded every payment (both, for a double debit)? Then Rakshak will check the RBI refund deadline.",
  continueFraud: "Rakshak will now take the next step on your case.",
  continueBtn: "Continue", goToChat: "Continue in Help →",
  continueMsg: "I have uploaded and confirmed my payment screenshot(s). Please continue.",
};
const hi: typeof en = {
  appName: "Paytm रक्षक", tagline: "आपका UPI सुरक्षा साथी",
  homeFraud: "मेरे साथ धोखा हुआ", homeFraudSub: "किसी ने मेरे पैसे ले लिए। शिकायत और वापसी में मदद करें।",
  homePay: "पेमेंट अटका या दो बार कटा", homePaySub: "पैसे कट गए पर पेमेंट फेल हुआ या दोहराया गया।",
  homeCheck: "पेमेंट से पहले जाँचें", homeCheckSub: "क्या यह UPI ID, मैसेज या दुकान सुरक्षित है?",
  chat: "मदद", evidence: "सबूत", complaints: "शिकायतें", tracker: "ट्रैकर", audit: "ऑडिट",
  send: "भेजें", typeHere: "क्या हुआ, लिखें या बोलें…", mic: "बोलें", listening: "सुन रहा हूँ…",
  upload: "पेमेंट का स्क्रीनशॉट डालें", manual: "खुद से विवरण भरें", confirm: "ये जानकारी सही है, पक्का करें",
  approve: "मंज़ूर करें", filed: "मैंने जमा कर दिया", reference: "रेफ़रेंस / acknowledgement नंबर", copy: "कॉपी", pdf: "PDF",
  call1930: "अभी 1930 पर कॉल करें", talkPerson: "किसी व्यक्ति से बात करें", refundArrived: "मेरा रिफंड आ गया", caseResolved: "केस हल हुआ मानें",
  check: "जाँचें", upiId: "UPI ID", message: "आपको मिला मैसेज", shop: "दुकान का नाम (वैकल्पिक)",
  sandbox: "सैंडबॉक्स", back: "वापस", notChecked: "जाँच नहीं हो सकी", language: "भाषा",
  loading: "काम चल रहा है…", newCase: "नया केस शुरू करें",
  evConfirmed: "स्क्रीनशॉट पक्का हो गया ✓",
  continuePay: "सभी पेमेंट डाल दिए (दो बार कटे तो दोनों)? तो रक्षक RBI रिफंड की समय-सीमा जाँचेगा।",
  continueFraud: "रक्षक अब आपके केस में अगला कदम उठाएगा।",
  continueBtn: "आगे बढ़ें", goToChat: "मदद में आगे बढ़ें →",
  continueMsg: "मैंने पेमेंट के स्क्रीनशॉट डालकर पक्के कर दिए हैं। कृपया आगे बढ़ें।",
};

export type Dict = typeof en;
export const dict: Record<Lang, Dict> = { en, hi };
