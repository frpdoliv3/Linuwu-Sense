#!/usr/bin/env python3
"""
Linuwu-Sense Control Script
A Python script to control the Linuwu-Sense kernel module for Acer Predator/Nitro laptops.

This script provides an easy-to-use interface for controlling:
- Thermal profiles and fan speeds
- Battery management (limiter, calibration)
- RGB keyboard lighting (four-zone keyboards)
- Miscellaneous settings (backlight timeout, boot animation, LCD override, USB charging)

Author: Inspired by acer-predator-turbo-and-rgb-keyboard-linux-module
License: GPL-3.0
"""

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Optional, Dict, Any

# Configuration
CONFIG_DIR = Path.home() / ".config" / "linuwu-sense" / "saved_profiles"

# Sysfs paths - these will be detected automatically
PREDATOR_SENSE_PATH = "/sys/module/linuwu_sense/drivers/platform:acer-wmi/acer-wmi/predator_sense"
NITRO_SENSE_PATH = "/sys/module/linuwu_sense/drivers/platform:acer-wmi/acer-wmi/nitro_sense"
FOUR_ZONED_KB_PATH = "/sys/module/linuwu_sense/drivers/platform:acer-wmi/acer-wmi/four_zoned_kb"

LIGHTING_MODES = ("four_zone_mode", "per_zone_mode")
EFFECT_LIMITS = (7, 9, 100, 2, 255, 255, 255)


def validate_effect(values):
    fields = ("mode", "speed", "brightness", "direction", "red", "green", "blue")
    for field, value, limit in zip(fields, values, EFFECT_LIMITS):
        if not 0 <= value <= limit:
            raise ValueError(f"{field} must be between 0 and {limit}")
    if values[0] in (3, 4) and values[3] == 0:
        raise ValueError("wave and shifting require direction 1 or 2")


def select_lighting(profile):
    """Choose one lighting control before any part of a profile is applied."""
    modes = [key for key in LIGHTING_MODES if key in profile]
    if "active_mode" in profile:
        if profile["active_mode"] not in modes:
            raise ValueError("Missing or invalid active lighting mode")
        return profile["active_mode"]
    if len(modes) > 1:
        raise ValueError("Ambiguous lighting profile. Remove the inactive mode or set active_mode")
    return modes[0] if modes else None


SWITCHES = ("battery_limiter", "backlight_timeout", "boot_animation_sound", "lcd_override")
PROFILE_CONTROLS = ("fan_speed", *SWITCHES, "usb_charging")


def unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate profile field")
    return record


def validate_profile(profile):
    """Build the complete set of validated sysfs writes before applying any."""
    if not isinstance(profile, dict):
        raise ValueError("Expected a profile object")
    lighting = select_lighting(profile)
    writes = {}
    for key, value in profile.items():
        if key == "active_mode":
            continue
        if not isinstance(value, str):
            raise ValueError(f"Invalid value for {key}")
        if key in SWITCHES or key == "battery_calibration":
            valid = value in ("0", "1")
        elif key == "usb_charging":
            valid = value in ("0", "10", "20", "30")
        elif key in ("fan_speed", *LIGHTING_MODES):
            fields = value.split(",")
            if key == "per_zone_mode":
                if len(fields) != 5 or not all(re.fullmatch(r"[a-fA-F0-9]{6}", x)
                                               for x in fields[:4]):
                    raise ValueError("Invalid zone colors")
                fields = fields[4:]
                limits = (100,)
            elif key == "four_zone_mode":
                limits = EFFECT_LIMITS
            else:
                limits = (100, 100)
            valid = len(fields) == len(limits) and all(
                re.fullmatch(r"0|[1-9][0-9]{0,2}", field) and int(field) <= limit
                for field, limit in zip(fields, limits))
            if valid and key == "four_zone_mode":
                validate_effect(tuple(map(int, fields)))
        else:
            raise ValueError(f"Unknown profile field {key}")
        if not valid:
            raise ValueError(f"Invalid or unavailable value for {key}")
        # Calibration is a one-shot action. Older snapshots included its status.
        if key in PROFILE_CONTROLS or key == lighting:
            writes[key] = value
    if not writes:
        raise ValueError("No restorable settings")
    return writes


def switch_status(value, on="Enabled", off="Disabled"):
    return {"1": on, "0": off}.get(value, "Unknown")


class LinuwuSenseController:
    """Main controller class for Linuwu-Sense module."""
    
    def __init__(self):
        self.sense_path = self._detect_sense_path()
        self.four_zone_path = FOUR_ZONED_KB_PATH if os.path.exists(FOUR_ZONED_KB_PATH) else None
        
    def _detect_sense_path(self) -> Optional[str]:
        """Detect whether this is a Predator or Nitro laptop."""
        if os.path.exists(PREDATOR_SENSE_PATH):
            return PREDATOR_SENSE_PATH
        elif os.path.exists(NITRO_SENSE_PATH):
            return NITRO_SENSE_PATH
        return None
    
    def _read_sysfs(self, attribute: str) -> Optional[str]:
        """Read from sysfs attribute."""
        if not self.sense_path:
            return None
        try:
            with open(os.path.join(self.sense_path, attribute), 'r') as f:
                return f.read().strip()
        except (FileNotFoundError, PermissionError, OSError):
            return None
    
    def _write_sysfs(self, attribute: str, value: str) -> bool:
        """Write to sysfs attribute."""
        if not self.sense_path:
            return False
        try:
            with open(os.path.join(self.sense_path, attribute), 'w') as f:
                f.write(value)
            return True
        except (FileNotFoundError, PermissionError, OSError):
            return False
    
    def _read_four_zone_sysfs(self, attribute: str) -> Optional[str]:
        """Read from four-zone keyboard sysfs attribute."""
        if not self.four_zone_path:
            return None
        try:
            with open(os.path.join(self.four_zone_path, attribute), 'r') as f:
                return f.read().strip()
        except (FileNotFoundError, PermissionError, OSError):
            return None
    
    def _write_four_zone_sysfs(self, attribute: str, value: str) -> bool:
        """Write to four-zone keyboard sysfs attribute."""
        if not self.four_zone_path:
            return False
        try:
            with open(os.path.join(self.four_zone_path, attribute), 'w') as f:
                f.write(value)
            return True
        except (FileNotFoundError, PermissionError, OSError):
            return False
    
    def get_status(self, *, for_profile=False) -> Dict[str, Any]:
        """Get current status of all available controls."""
        status = {}
        
        if not self.sense_path:
            status['error'] = "Linuwu-Sense module not detected or not loaded"
            return status
        
        # Absent controls are normal on some models. Once advertised, a
        # control must yield a valid reading for a complete named profile.
        if for_profile:
            available = set(os.listdir(self.sense_path))
            controls = [key for key in PROFILE_CONTROLS if key in available]
        else:
            controls = (*PROFILE_CONTROLS, "battery_calibration")
        for key in controls:
            value = self._read_sysfs(key)
            if value is not None:
                status[key] = value
            elif for_profile:
                return {"error": f"Could not read {key}"}

        # The last lighting write selects the mode, so never replay both.
        if self.four_zone_path:
            mode = self._read_four_zone_sysfs("active_mode")
            value = self._read_four_zone_sysfs(mode) if mode in LIGHTING_MODES else None
            if value and mode == self._read_four_zone_sysfs("active_mode"):
                status[mode] = value
            elif for_profile:
                status["error"] = "Could not capture a stable active keyboard mode"

        return status
    
    def set_fan_speed(self, cpu_speed: int, gpu_speed: int) -> bool:
        """Set CPU and GPU fan speeds (0-100, 0 = auto)."""
        if not (0 <= cpu_speed <= 100 and 0 <= gpu_speed <= 100):
            print("Error: Fan speeds must be between 0 and 100")
            return False
        
        return self._write_sysfs('fan_speed', f"{cpu_speed},{gpu_speed}")
    
    def set_battery_limiter(self, enabled: bool) -> bool:
        """Enable or disable battery charging limiter (80% limit)."""
        return self._write_sysfs('battery_limiter', '1' if enabled else '0')
    
    def set_battery_calibration(self, start: bool) -> bool:
        """Start or stop battery calibration."""
        return self._write_sysfs('battery_calibration', '1' if start else '0')
    
    def set_backlight_timeout(self, enabled: bool) -> bool:
        """Enable or disable keyboard backlight timeout (30 seconds)."""
        return self._write_sysfs('backlight_timeout', '1' if enabled else '0')
    
    def set_boot_animation_sound(self, enabled: bool) -> bool:
        """Enable or disable custom boot animation and sound."""
        return self._write_sysfs('boot_animation_sound', '1' if enabled else '0')
    
    def set_lcd_override(self, enabled: bool) -> bool:
        """Enable or disable LCD override (reduces latency and ghosting)."""
        return self._write_sysfs('lcd_override', '1' if enabled else '0')
    
    def set_usb_charging(self, level: int) -> bool:
        """Set USB charging level (0=disabled, 10/20/30=power until battery reaches that %)."""
        if level not in [0, 10, 20, 30]:
            print("Error: USB charging level must be 0, 10, 20, or 30")
            return False
        
        return self._write_sysfs('usb_charging', str(level))
    
    def set_four_zone_mode(self, mode: int, speed: int, brightness: int, 
                          direction: int, red: int, green: int, blue: int) -> bool:
        """Set four-zone RGB keyboard mode.
        
        Modes:
        0: Static - Fixed color, no animation
        1: Breathing - Color fades in and out
        2: Neon - Neon glow effect (black color)
        3: Wave - Wave-like effect across keyboard
        4: Shifting - Shifting light effect
        5: Zoom - Zoom effect
        6: Meteor - Meteor-like effect
        7: Twinkling - Twinkling light effect
        """
        try:
            validate_effect((mode, speed, brightness, direction, red, green, blue))
        except ValueError as error:
            print(f"Error: {error}")
            return False
        
        return self._write_four_zone_sysfs('four_zone_mode', 
                                         f"{mode},{speed},{brightness},{direction},{red},{green},{blue}")
    
    def set_per_zone_mode(self, zone1_color: str, zone2_color: str, 
                         zone3_color: str, zone4_color: str, brightness: int) -> bool:
        """Set individual colors for each of the four keyboard zones.
        
        Colors should be in hex format (e.g., '4287f5' for RGB values).
        """
        if not (0 <= brightness <= 100):
            print("Error: Brightness must be between 0 and 100")
            return False
        
        # Validate hex colors
        for i, color in enumerate([zone1_color, zone2_color, zone3_color, zone4_color], 1):
            if len(color) != 6 or not all(c in '0123456789abcdefABCDEF' for c in color):
                print(f"Error: Zone {i} color must be a 6-digit hex value (e.g., '4287f5')")
                return False
        
        return self._write_four_zone_sysfs('per_zone_mode', 
                                         f"{zone1_color},{zone2_color},{zone3_color},{zone4_color},{brightness}")
    
    def save_profile(self, name: str) -> bool:
        """Save current settings as a profile."""
        try:
            current_status = self.get_status(for_profile=True)
            if 'error' in current_status:
                print(f"Error: {current_status['error']}")
                return False
            
            current_status = validate_profile(current_status)
            profile_path = CONFIG_DIR / f"{name}.json"
            if profile_path.parent != CONFIG_DIR:
                raise ValueError("Expected a profile name in saved_profiles")
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            tmp = tempfile.NamedTemporaryFile(mode="w", dir=CONFIG_DIR, delete=False)
            try:
                with tmp:
                    json.dump(current_status, tmp, indent=2)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(tmp.name, profile_path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            print(f"Profile '{name}' saved successfully")
            return True
        except Exception as e:
            print(f"Error saving profile: {e}")
            return False
    
    def load_profile(self, name: str) -> bool:
        """Load settings from a profile."""
        try:
            profile_path = CONFIG_DIR / f"{name}.json"
            if not profile_path.exists():
                print(f"Profile '{name}' not found")
                return False
            
            with open(profile_path, 'r') as f:
                profile_data = json.load(f, object_pairs_hook=unique_fields)
            writes = validate_profile(profile_data)
            if not self.four_zone_path and any(key in LIGHTING_MODES for key in writes):
                raise ValueError("Keyboard lighting unavailable")

            success = True
            for key, value in writes.items():
                write = self._write_four_zone_sysfs if key in LIGHTING_MODES else self._write_sysfs
                if not write(key, value):
                    print(f"Failed to apply {key}")
                    success = False

            if success:
                print(f"Profile '{name}' loaded successfully")
            else:
                print(f"Profile '{name}' loaded with some errors")
            
            return success
            
        except Exception as e:
            print(f"Error loading profile: {e}")
            return False
    
    def list_profiles(self) -> None:
        """List all saved profiles."""
        profiles = list(CONFIG_DIR.glob("*.json"))
        if not profiles:
            print("No saved profiles found")
            return
        
        print("Saved profiles:")
        for profile in sorted(profiles):
            print(f"  {profile.stem}")


class FourZoneMode(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        try:
            validate_effect(values)
        except ValueError as error:
            raise argparse.ArgumentError(self, str(error)) from error
        setattr(namespace, self.dest, values)


class PerZoneMode(argparse.Action):
    """Parse four hex colors and one decimal brightness before running actions."""

    def __call__(self, parser, namespace, values, option_string=None):
        colors, brightness = values[:4], values[4]
        if not all(re.fullmatch(r"[a-fA-F0-9]{6}", color) for color in colors):
            raise argparse.ArgumentError(self, "expected four six-digit hex colors")
        if not re.fullmatch(r"[0-9]{1,3}", brightness) or int(brightness) > 100:
            raise argparse.ArgumentError(self, "brightness must be an integer from 0 to 100")
        setattr(namespace, self.dest, (*colors, int(brightness)))


def main():
    """Main function with argument parsing."""
    parser = argparse.ArgumentParser(
        description="Linuwu-Sense Control Script - Control Acer Predator/Nitro laptop features",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Show current status
  linuwu-sense --status

  # Set fan speeds (CPU=50%, GPU=70%)
  linuwu-sense --fan-speed 50 70

  # Enable battery limiter
  linuwu-sense --battery-limiter

  # Set four-zone RGB to breathing mode (purple, speed=4, brightness=100)
  linuwu-sense --four-zone-mode 1 4 100 1 255 0 255

  # Set per-zone colors (all zones blue, brightness=100)
  linuwu-sense --per-zone-mode 4287f5 4287f5 4287f5 4287f5 100

  # Save current settings as 'gaming'
  linuwu-sense --save-profile gaming

  # Load 'gaming' profile
  linuwu-sense --load-profile gaming

  # List all saved profiles
  linuwu-sense --list-profiles
        """
    )
    
    # Status and info
    parser.add_argument('--status', action='store_true', 
                       help='Show current status of all controls')
    parser.add_argument('--list-profiles', action='store_true',
                       help='List all saved profiles')
    
    # Fan control
    parser.add_argument('--fan-speed', nargs=2, type=int, choices=range(101), metavar=('CPU', 'GPU'),
                       help='Set CPU and GPU fan speeds (0-100, 0=auto)')
    
    # Battery control
    parser.add_argument('--battery-limiter', action='store_true',
                       help='Enable battery charging limiter (80%% limit)')
    parser.add_argument('--no-battery-limiter', action='store_true',
                       help='Disable battery charging limiter')
    parser.add_argument('--battery-calibration', action='store_true',
                       help='Start battery calibration')
    parser.add_argument('--stop-battery-calibration', action='store_true',
                       help='Stop battery calibration')
    
    # RGB keyboard control
    parser.add_argument('--four-zone-mode', nargs=7, type=int, action=FourZoneMode,
                       metavar=('MODE', 'SPEED', 'BRIGHTNESS', 'DIRECTION', 'RED', 'GREEN', 'BLUE'),
                       help='Set four-zone RGB mode (0-7, 0-9, 0-100, 0-2, 0-255, 0-255, 0-255)')
    parser.add_argument('--per-zone-mode', nargs=5, action=PerZoneMode,
                       metavar=('ZONE1', 'ZONE2', 'ZONE3', 'ZONE4', 'BRIGHTNESS'),
                       help='Set per-zone colors (hex colors, 0-100 brightness)')
    
    # Miscellaneous controls
    parser.add_argument('--backlight-timeout', action='store_true',
                       help='Enable keyboard backlight timeout (30 seconds)')
    parser.add_argument('--no-backlight-timeout', action='store_true',
                       help='Disable keyboard backlight timeout')
    parser.add_argument('--boot-animation', action='store_true',
                       help='Enable custom boot animation and sound')
    parser.add_argument('--no-boot-animation', action='store_true',
                       help='Disable custom boot animation and sound')
    parser.add_argument('--lcd-override', action='store_true',
                       help='Enable LCD override (reduces latency)')
    parser.add_argument('--no-lcd-override', action='store_true',
                       help='Disable LCD override')
    parser.add_argument('--usb-charging', type=int, choices=[0, 10, 20, 30],
                       metavar='LEVEL',
                       help='Set USB charging level (0=disabled, 10/20/30=power until battery reaches that %%)')
    
    # Profile management
    parser.add_argument('--save-profile', type=str, metavar='NAME',
                       help='Save current settings as a profile')
    parser.add_argument('--load-profile', type=str, metavar='NAME',
                       help='Load settings from a profile')
    
    args = parser.parse_args()
    
    # Create controller
    controller = LinuwuSenseController()
    
    # Handle status request
    if args.status:
        status = controller.get_status()
        if 'error' in status:
            print(f"Error: {status['error']}")
            sys.exit(1)
        
        print("Linuwu-Sense Status:")
        print("=" * 50)
        
        if 'fan_speed' in status:
            print(f"Fan Speed: {status['fan_speed']}")
        
        labels = {"battery_limiter": "Battery Limiter", "backlight_timeout": "Backlight Timeout",
                  "boot_animation_sound": "Boot Animation", "lcd_override": "LCD Override"}
        for key, label in labels.items():
            if key in status:
                print(f"{label}: {switch_status(status[key])}")
        if "battery_calibration" in status:
            calibration = switch_status(status["battery_calibration"], "Active", "Inactive")
            print(f"Battery Calibration: {calibration}")
        if "usb_charging" in status:
            level = status["usb_charging"]
            print("USB Charging:", f"{level}%" if level in ("0", "10", "20", "30") else "Unknown")

        if 'four_zone_mode' in status:
            print(f"Four-Zone Mode: {status['four_zone_mode']}")
        
        if 'per_zone_mode' in status:
            print(f"Per-Zone Mode: {status['per_zone_mode']}")
        
        return
    
    # Handle profile listing
    if args.list_profiles:
        controller.list_profiles()
        return
    
    # Handle profile operations
    if args.save_profile is not None:
        return 0 if controller.save_profile(args.save_profile) else 1
    
    if args.load_profile is not None:
        return 0 if controller.load_profile(args.load_profile) else 1
    
    # Handle fan speed
    if args.fan_speed:
        cpu, gpu = args.fan_speed
        if controller.set_fan_speed(cpu, gpu):
            print(f"Fan speeds set: CPU={cpu}%, GPU={gpu}%")
        else:
            print("Failed to set fan speeds")
            sys.exit(1)
    
    # Handle battery controls
    if args.battery_limiter:
        if controller.set_battery_limiter(True):
            print("Battery limiter enabled")
        else:
            print("Failed to enable battery limiter")
            sys.exit(1)
    
    if args.no_battery_limiter:
        if controller.set_battery_limiter(False):
            print("Battery limiter disabled")
        else:
            print("Failed to disable battery limiter")
            sys.exit(1)
    
    if args.battery_calibration:
        if controller.set_battery_calibration(True):
            print("Battery calibration started")
        else:
            print("Failed to start battery calibration")
            sys.exit(1)
    
    if args.stop_battery_calibration:
        if controller.set_battery_calibration(False):
            print("Battery calibration stopped")
        else:
            print("Failed to stop battery calibration")
            sys.exit(1)
    
    # Handle RGB controls
    if args.four_zone_mode:
        mode, speed, brightness, direction, red, green, blue = args.four_zone_mode
        if controller.set_four_zone_mode(mode, speed, brightness, direction, red, green, blue):
            print(f"Four-zone mode set: mode={mode}, speed={speed}, brightness={brightness}%")
        else:
            print("Failed to set four-zone mode")
            sys.exit(1)
    
    if args.per_zone_mode:
        zone1, zone2, zone3, zone4, brightness = args.per_zone_mode
        if controller.set_per_zone_mode(zone1, zone2, zone3, zone4, brightness):
            print(f"Per-zone mode set: zones={zone1},{zone2},{zone3},{zone4}, brightness={brightness}%")
        else:
            print("Failed to set per-zone mode")
            sys.exit(1)
    
    # Handle miscellaneous controls
    if args.backlight_timeout:
        if controller.set_backlight_timeout(True):
            print("Backlight timeout enabled")
        else:
            print("Failed to enable backlight timeout")
            sys.exit(1)
    
    if args.no_backlight_timeout:
        if controller.set_backlight_timeout(False):
            print("Backlight timeout disabled")
        else:
            print("Failed to disable backlight timeout")
            sys.exit(1)
    
    if args.boot_animation:
        if controller.set_boot_animation_sound(True):
            print("Boot animation enabled")
        else:
            print("Failed to enable boot animation")
            sys.exit(1)
    
    if args.no_boot_animation:
        if controller.set_boot_animation_sound(False):
            print("Boot animation disabled")
        else:
            print("Failed to disable boot animation")
            sys.exit(1)
    
    if args.lcd_override:
        if controller.set_lcd_override(True):
            print("LCD override enabled")
        else:
            print("Failed to enable LCD override")
            sys.exit(1)
    
    if args.no_lcd_override:
        if controller.set_lcd_override(False):
            print("LCD override disabled")
        else:
            print("Failed to disable LCD override")
            sys.exit(1)
    
    if args.usb_charging is not None:
        if controller.set_usb_charging(args.usb_charging):
            if args.usb_charging == 0:
                print("USB charging disabled")
            else:
                print(f"USB charging set to {args.usb_charging}%")
        else:
            print("Failed to set USB charging")
            sys.exit(1)
    
    # If no arguments provided, show help
    if len(sys.argv) == 1:
        parser.print_help()


if __name__ == "__main__":
    sys.exit(main())
