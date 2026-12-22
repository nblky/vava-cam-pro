"""VAVA Home integration constants."""
from homeassistant.const import Platform

DOMAIN = 'vava_home'
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT, Platform.CAMERA, Platform.SELECT, Platform.SWITCH, Platform.NUMBER]
CONF_URL = 'url'
CONF_TOKEN = 'token'
