"""Product-copy language rules; marketplace and artwork language remain independent."""


FRENCH_COPY_DEVELOPERS = frozenset({'演示人员028', '演示人员029', '演示人员003'})


def requires_french_copy(developer):
    return str(developer or '').strip() in FRENCH_COPY_DEVELOPERS


def developer_from_product_info(product_info):
    info = product_info if isinstance(product_info, dict) else {}
    return str(info.get('developer') or info.get('productDeveloper')
               or info.get('product_developer') or '').strip()


def copy_language_meta(language_meta, developer):
    if not requires_french_copy(developer):
        return language_meta
    return {**language_meta, 'lang_code': 'fr', 'lang_name_zh': '法语', 'lang_name_native': 'français'}


def with_copy_language_instruction(prompt, developer):
    if not requires_french_copy(developer):
        return prompt
    return prompt + (
        '\n\n=== 开发人固定文案语言（优先于上文语言要求）===\n'
        'Write ALL product copy, including the title, Item Highlights, bullets, description '
        'and backend search terms, only in French (français), even if earlier instructions '
        'or reference keywords use another language. Keep the configured marketplace, '
        'product facts, quantities, units, SKU and required field markers unchanged. '
        'Translate narrative copy only; never translate schema enum codes, attribute '
        'identifiers or other required structured values.\n'
    )
