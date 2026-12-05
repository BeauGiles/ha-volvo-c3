"""Constants for Volvo C3 integration."""

DOMAIN = "volvo_au"

# Config entry keys
CONF_VIN = "vin"
CONF_DPOP_PRIVATE_KEY_PEM = "dpop_private_key_pem"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_ID_TOKEN = "id_token"
CONF_APP_INSTALLATION_ID = "app_installation_id"
CONF_MODEL_NAME = "model_name"
CONF_MODEL_YEAR = "model_year"
CONF_REGISTRATION_PLATE = "registration_plate"
CONF_IDLE_INTERVAL = "idle_interval"      # options: seconds between polls while the car is quiet
CONF_DRIVING_JOURNAL = "driving_journal"      # options: read the trip journal (opt in, default off)
CONF_CLIMATE_TIMERS = "climate_timers"        # options: parking climate timers (opt in, default off)
CONF_LIVE_UPDATES = "live_updates"          # options: keep update streams open (default on)
CONF_SETTINGS_INTERVAL = "settings_interval"  # options: minutes between charge/timer settings reads while parked
DEFAULT_SETTINGS_MINUTES = 30
CONF_ACTIVE_INTERVAL = "active_interval"  # options: seconds between polls while something is happening

# Cadence (seconds)
POLL_IDLE = 600       # 10 min when the car is dormant (live updates bring changes)
POLL_ACTIVE = 120     # 2 min when "interesting" (charging, doors open, in use)

# Volvo OAuth / API
ISSUER = "https://volvoid.eu.volvocars.com"
TOKEN_URL = f"{ISSUER}/as/token.oauth2"
AUTHORIZE_URL = f"{ISSUER}/as/authorization.oauth2"
CLIENT_ID = "nxpwptn_10"
REDIRECT_URI = "volvooncall://auth/callback"
USER_AGENT = "vca-ios/7.6.0"

SCOPES = (
    "openid email profile phone address "
    "care_by_volvo:financial_information:invoice:read "
    "care_by_volvo:financial_information:payment_method "
    "care_by_volvo:subscription:read "
    "customer:attributes customer:attributes:write "
    "vehicle:attributes order:attributes "
    "account_link:link:admin:read "
    "volvo_on_call:all"
)
ACR_VALUES = "urn:volvoid:aal:bronze:2sv"
UI_LOCALES = "en-GB"

API_BASE = "https://cepmobtoken.kr.prod.c3.volvocars.com"
# Wait for a car command reply. A normal reply takes under 1 s; a stalled one did not come in 120 s (15 Nov 2026).
COMMAND_TIMEOUT_S = 60.0
DEFAULT_APP_INSTALLATION_ID = "2EE3A7A9-870F-4B74-BA09-E6BFB713CDA7"

# Car connectivity (16 Nov 2026). The car went offline at 19:32 (weak mobile signal),
# but Volvo's server still answered every command with HTTP 200, so HA believed the commands worked.
# online.py reads an explicit connectivity value from the availability reply when Volvo sends one.
# If there is none, it may use the newest car-side timestamp. That fallback is OFF (0) on purpose:
# a parked, online car also keeps its old values for hours (on 16 Nov the sensors did not change from 15:53,
# but the car was online until 19:32), so "old timestamp" alone would refuse commands on a healthy car
# every morning. Set this to a number of seconds only after the live timestamp fields are known to be a heartbeat.
OFFLINE_AFTER_S = 0
