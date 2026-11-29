"""Shared SQL eligibility for locally received RF, never node-cache observations."""
import re


def rf_sql(alias='p'):
    """Internal SQL aliases only; user selections remain bound query arguments."""
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', alias):
        raise ValueError('Invalid SQL alias')
    raw = f"CASE WHEN json_valid({alias}.raw_json) THEN {alias}.raw_json ELSE '{{}}' END"
    return f"""(
        COALESCE({alias}.observation_type,'LIVE')='LIVE'
        AND {alias}.from_num IS NOT NULL
        AND {alias}.from_num != @@RECEIVER_NUM@@
        AND printf('!%08x',{alias}.from_num) != COALESCE(json_extract({raw},'$._collectorReceiverId'),'@@RECEIVER_ID@@')
        AND COALESCE({alias}.transport,'') NOT IN ('TRANSPORT_MQTT','TRANSPORT_INTERNAL')
        AND COALESCE(json_extract({raw},'$.viaMqtt'),0)=0
        AND COALESCE(json_extract({raw},'$.via_mqtt'),0)=0
        AND ({alias}.transport='TRANSPORT_LORA' OR {alias}.rx_snr IS NOT NULL OR {alias}.rx_rssi IS NOT NULL)
    )"""
