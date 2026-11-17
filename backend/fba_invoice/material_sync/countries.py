ALIASES = {"AU": "澳洲", "澳大利亚": "澳洲", "UK": "英国", "DE": "德国", "FR": "法国", "CA": "加拿大", "US": "美国"}


def normalize_country(name):
    text = str(name).strip()
    return ALIASES.get(text.upper(), text)


def country_matches(title, country):
    
    return normalize_country(title) == normalize_country(country)
