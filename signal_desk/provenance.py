EXCHANGES = {
    "nseindia.com", "www.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.com",
    "bseindia.com", "www.bseindia.com", "api.bseindia.com",
    "rbi.org.in", "www.rbi.org.in", "sebi.gov.in", "www.sebi.gov.in",
}
COMPANY_IR = {
    "ril.com": "RELIANCE.NS", "ongcindia.com": "ONGC.NS", "tcs.com": "TCS.NS",
    "infosys.com": "INFY.NS", "hcltech.com": "HCLTECH.NS", "hdfcbank.com": "HDFCBANK.NS",
    "icicibank.com": "ICICIBANK.NS", "axisbank.com": "AXISBANK.NS", "itcportal.com": "ITC.NS",
    "hul.co.in": "HINDUNILVR.NS", "tatasteel.com": "TATASTEEL.NS", "jswsteel.in": "JSWSTEEL.NS",
    "sunpharma.com": "SUNPHARMA.NS", "cipla.com": "CIPLA.NS", "marutisuzuki.com": "MARUTI.NS",
}
MEDIA = {
    "reuters.com": "reuters", "moneycontrol.com": "network18",
    "economictimes.indiatimes.com": "times-group", "livemint.com": "ht-media",
}
MEDIA_HOSTS = MEDIA | {f"www.{domain}": publisher for domain, publisher in MEDIA.items()
                       if domain != "economictimes.indiatimes.com"}
COMPANY_HOSTS = COMPANY_IR | {f"www.{domain}": issuer for domain, issuer in COMPANY_IR.items()}


def normalized_host(domain):
    return (domain or "").lower().removesuffix(".")


def tier_for(domain):
    host = normalized_host(domain)
    if host in EXCHANGES or host in COMPANY_HOSTS:
        return 1
    return 2 if host in MEDIA_HOSTS else 3


def publisher_for(domain, ticker):
    """Return a verified publisher group usable for this issuer."""
    host = normalized_host(domain)
    if host in EXCHANGES:
        return host
    if COMPANY_HOSTS.get(host) == ticker:
        return ticker
    return MEDIA_HOSTS.get(host)
