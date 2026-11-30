"""Constante pentru integrarea Rețele Electrice România."""

from datetime import timedelta

DOMAIN = "retele_electrice_ro"

BASE_URL = "https://contulmeu.reteleelectrice.ro"
LOGIN_PATH = "/PEDRO_SiteLogin"
HOME_PATH = "/s/"
AURA_PATH = "/s/sfsites/aura"
PAGE_INSTANT = "/PED_ProxyCallWSAsynSmartMeterIstantData"
PAGE_HISTORY = "/PED_ProxyCallWSAsync_SmartMeter_Vf"
TOKEN_COOKIE_PREFIX = "__Host-ERIC_PROD"
PORTAL_TIMEZONE = "Europe/Bucharest"

CONF_PODS = "pods"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_PRICE_PER_KWH = "price_per_kwh"
CONF_REFERENCE_READING = "reference_reading"

DEFAULT_SCAN_INTERVAL = 60  # minute
MIN_SCAN_INTERVAL = 60

REFERENCE_REAL = "real"
REFERENCE_ANY = "any"
DEFAULT_REFERENCE_READING = REFERENCE_ANY

# Istoricul citirilor se schimbă rar: se reîmprospătează cel mult la 6 ore.
HISTORY_REFRESH = timedelta(hours=6)
HISTORY_RETRY = timedelta(hours=1)
HISTORY_WINDOW_DAYS = 90

ENERGY_ACTIVE = "EA"  # 1.8.0, energie activă consumată

# Câmpuri POD expuse (whitelist). Cheia este câmpul portalului, valoarea numele
# atributului. CNP, titular, adresă și seria contorului NU se expun.
POD_ATTRIBUTES: dict[str, str] = {
    "Absorbed_Power_KW__c": "absorbed_power_kw",
    "Absorbed_Power_KVA__c": "absorbed_power_kva",
    "Contract_Type__c": "contract_type",
    "Contract_State__c": "contract_state",
    "Smart_meter__c": "smart_meter",
    "IsSmartMeter__c": "is_smart_meter",
    "Remotely_read_meter__c": "remotely_read_meter",
    "EA_METER_TYPE__c": "meter_type",
    "EA_CONSTANT__c": "meter_constant",
    "Voltage_Level__c": "voltage_level",
    "Zone_Cod__c": "zone_code",
    "DistributionCompany__c": "distribution_company",
    "isProductor__c": "is_producer",
    "MeasurementPeriod__c": "measurement_period",
    "ContractStartDate__c": "contract_start_date",
    "TARIFF__c": "tariff",
    "Market_Type__c": "market_type",
}

# Date de identificare a contorului/locului, expuse doar ca senzori de diagnostic
# (cerute explicit de utilizator). Nu intră niciodată în loguri.
IDENTITY_FIELDS: dict[str, str] = {
    "EA_METER_SERIE__c": "meter_serial",
    "POD_Address__c": "address",
}
ADDRESS_FALLBACK_FIELDS: tuple[str, ...] = (
    "Description_Street__c",
    "House_Number__c",
    "City__c",
    "County__c",
)
