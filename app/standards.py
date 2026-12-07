"""Find technical-standard references in patent text. A mention is not a declaration of essentiality."""
import re

PATTERNS = [
    ("3GPP (4G/5G)", r"3GPP(?:2)?(?:\s+T[SR]\s*\d\d\.\d{3})?|\bT[SR]\s?(?:2[1-9]|3[3-8])\.\d{3}\b|\bE-UTRA\b|\b5G NR\b"),
    ("IEEE 802.11 (Wi-Fi)", r"(?:IEEE\s*)?802\.11[a-z]{0,2}\b"),
    ("IEEE 802.15 / Zigbee", r"(?:IEEE\s*)?802\.15(?:\.\d\w?)?|\bZigBee\b"),
    ("IEEE 802.3 / Ethernet", r"(?:IEEE\s*)?802\.3\w{0,2}\b"),
    ("Other IEEE", r"IEEE\s*(?:Std\.?\s*)?(?!802\.(?:11|15|3))(?:802\.\d+|\d{3,4})(?:\.\d+)?"),
    ("Bluetooth", r"\bBluetooth\b"),
    ("ITU / video coding", r"\bITU-[TR]\b(?:\s*[A-Z]\.\d{3,4})?|\bH\.26[3-6]\b|\bHEVC\b|\bMPEG-\w+"),
    ("IETF RFC", r"\bRFC\s?\d{3,5}\b"),
    ("USB", r"\bUSB(?:\s?[234](?:\.\d)?|[- ]?C|\s+Power Delivery)\b"),
    ("PCIe / NVMe / CXL", r"\bPCI[- ]?(?:e|Express)\b|\bNVMe\b|\bCXL\b"),
    ("JEDEC memory", r"\bJEDEC\b|\bLP?DDR\d\w?\b|\bHBM\d?\b"),
    ("NFC / smart card", r"ISO(?:/IEC)?\s*(?:14443|18092|7816|15693)|\bNFC\b"),
    ("Wireless power (Qi)", r"\bQi\s+(?:standard|specification|protocol)|Wireless Power Consortium"),
    ("EV charging", r"\bCHAdeMO\b|ISO\s*15118|SAE\s*J1772|IEC\s*(?:61851|62196)|\bCombined Charging System\b"),
    ("SAE", r"\bSAE\s*(?:International\s*)?J?\d{3,5}\b"),
    ("ISO 26262 / AUTOSAR", r"ISO\s*26262|\bAUTOSAR\b|\bASIL[- ]?[A-D]\b"),
    ("CAN / LIN bus", r"\bCAN[- ](?:bus|FD)\b|\bcontroller area network\b|ISO\s*11898"),
    ("Health data (HL7/DICOM)", r"\bHL7\b|\bFHIR\b|\bDICOM\b"),
    ("NIST / FIPS", r"\bFIPS\b(?:\s*(?:PUB\s*)?\d+)?|\bNIST\s+(?:SP|special publication)[\s\d-]*"),
    ("OPC UA / industrial", r"\bOPC[- ]?UA\b|\bPROFINET\b|\bModbus\b|\bEtherCAT\b"),
    ("ASTM", r"\bASTM\s*(?:International\s*)?(?:standard\s*)?[A-G]?\s?-?\d{1,4}\b"),
    ("UL", r"\bUL\s?-?\d{2,5}[A-Z]?\b"),
    ("DIN / EN", r"\bDIN\s*(?:EN\s*)?(?:ISO\s*)?\d{3,5}\b|\bEN\s?\d{4,5}\b"),
    ("IEC", r"\bIEC\s*(?!15118|61851|62196|14443|18092|7816|15693)\d{4,5}(?:-\d+)*"),
    ("ISO", r"\bISO(?:/IEC)?\s*(?!26262|15118|14443|18092|7816|15693|11898)\d{3,5}(?:-\d+)*"),
    ("JIS", r"\bJIS\s*[A-Z]\s?\d{4}\b"),
]
RX = [(n, re.compile(p, re.I if n not in ("UL", "DIN / EN", "SAE") else 0)) for n, p in PATTERNS]


def find_standards(front: str, full: str) -> dict:
    """{family: {"refs": [strings], "front": bool}}; front = cited in title, abstract or claims."""
    out = {}
    for name, rx in RX:
        in_front = bool(rx.search(front))
        refs = []
        for m in rx.finditer(full + " " + front):
            s = re.sub(r"\s+", " ", m.group(0)).strip()
            if s.lower() not in [x.lower() for x in refs]:
                refs.append(s)
            if len(refs) >= 5:
                break
        if refs:
            out[name] = {"refs": refs, "front": in_front}
    return out
