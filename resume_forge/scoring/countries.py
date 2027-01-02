"""Country names as postings and people write them. One name per country; other spellings lead to it."""
from __future__ import annotations

NAMES = """Afghanistan|Albania|Algeria|Andorra|Angola|Argentina|Armenia|Australia|Austria|Azerbaijan|Bahamas|Bahrain|Bangladesh|Barbados
Belarus|Belgium|Belize|Benin|Bhutan|Bolivia|Bosnia and Herzegovina|Botswana|Brazil|Brunei|Bulgaria|Burkina Faso|Burundi|Cambodia|Cameroon
Canada|Cape Verde|Central African Republic|Chad|Chile|China|Colombia|Comoros|Congo|Costa Rica|Croatia|Cuba|Cyprus|Czech Republic|Denmark
Djibouti|Dominica|Dominican Republic|Ecuador|Egypt|El Salvador|Equatorial Guinea|Eritrea|Estonia|Eswatini|Ethiopia|Fiji|Finland|France
Gabon|Gambia|Georgia|Germany|Ghana|Greece|Grenada|Guatemala|Guinea|Guinea-Bissau|Guyana|Haiti|Honduras|Hong Kong|Hungary|Iceland|India
Indonesia|Iran|Iraq|Ireland|Israel|Italy|Ivory Coast|Jamaica|Japan|Jordan|Kazakhstan|Kenya|Kiribati|Kosovo|Kuwait|Kyrgyzstan|Laos|Latvia
Lebanon|Lesotho|Liberia|Libya|Liechtenstein|Lithuania|Luxembourg|Macau|Madagascar|Malawi|Malaysia|Maldives|Mali|Malta|Marshall Islands
Mauritania|Mauritius|Mexico|Micronesia|Moldova|Monaco|Mongolia|Montenegro|Morocco|Mozambique|Myanmar|Namibia|Nauru|Nepal|Netherlands
New Zealand|Nicaragua|Niger|Nigeria|North Korea|North Macedonia|Norway|Oman|Pakistan|Palau|Palestine|Panama|Papua New Guinea|Paraguay|Peru
Philippines|Poland|Portugal|Qatar|Romania|Russia|Rwanda|Saint Lucia|Samoa|San Marino|Saudi Arabia|Senegal|Serbia|Seychelles|Sierra Leone
Singapore|Slovakia|Slovenia|Solomon Islands|Somalia|South Africa|South Korea|South Sudan|Spain|Sri Lanka|Sudan|Suriname|Sweden|Switzerland
Syria|Taiwan|Tajikistan|Tanzania|Thailand|Timor-Leste|Togo|Tonga|Trinidad and Tobago|Tunisia|Turkey|Turkmenistan|Tuvalu|Uganda|Ukraine
United Arab Emirates|United Kingdom|United States|Uruguay|Uzbekistan|Vanuatu|Vatican City|Venezuela|Vietnam|Yemen|Zambia|Zimbabwe"""
ALSO = {"United States": "United States of America|USA|U.S.A.|US|U.S.|America",
        "United Kingdom": "UK|U.K.|Great Britain|Britain|England|Scotland|Wales|Northern Ireland",
        "United Arab Emirates": "UAE|U.A.E.", "Ireland": "Republic of Ireland", "Netherlands": "Holland", "Czech Republic": "Czechia",
        "South Korea": "Republic of Korea|Korea", "Turkey": "Türkiye", "China": "People's Republic of China", "Ivory Coast": "Côte d'Ivoire",
        "Myanmar": "Burma", "Russia": "Russian Federation", "Vietnam": "Viet Nam", "Cape Verde": "Cabo Verde"}
SPELLINGS = {name: name for name in NAMES.replace("\n", "|").split("|")} | {x: name for name, more in ALSO.items() for x in more.split("|")}
_BY_KEY = {k.lower().rstrip("."): v for k, v in SPELLINGS.items()}


def country_name(text: str) -> str | None:
    """The one name of a country, or None when the text is not a country."""
    key = " ".join(text.split()).lower().strip(" .")
    return _BY_KEY.get(key.removeprefix("the "))
