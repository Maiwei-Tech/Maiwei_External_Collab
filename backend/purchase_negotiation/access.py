"""Local preview access; shared production menu ACLs remain authoritative."""
import os


def local_preview_menus(granted):
    visible=set(granted)
    port=os.getenv('PORTAL_DEV_PORT','')
    preview=(os.getenv('PURCHASE_NEGOTIATION_LOCAL_PARENT_ACCESS')=='1'
             and os.getenv('PORTAL_PROCESS_ROLE')=='web'
             and os.getenv('PROMPT_GEN_WORKER_DISABLED')=='1'
             and port.isascii() and port.isdecimal() and 0<int(port)<65536)
    
    
    if preview and 'supply_chain' in visible:
        visible.add('purchase_negotiation')
    return visible
