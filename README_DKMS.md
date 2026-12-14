# Linuwu Sense DKMS Installation Guide

This guide explains how to install or uninstall the Linuwu Sense DKMS module. The DKMS module makes sure the driver is updated when newer kernels are installed.

## Prerequisites

Before installing, ensure you have:
- `dkms` package installed
- kernel headers 

  on Ubuntu/Debian:
  ```bash
  sudo apt-get install linux-headers-generic
  # or
  sudo apt-get install linux-headers-$(uname -r)
  ```
- `systemd` and Python 3.8+ (for saving and restoring settings)
- Root privileges

## Module signing

For Secure Boot, configure [DKMS signing](module_signing_readme) before installation. If you previously used the home directory MOK with the project hook, configure the same key in DKMS for unattended builds.

## Installation Methods

### Method 1: Using the Installer Script (Recommended)

The easiest way to install is by using the provided installer script:

```bash
# Make sure the script is executable
chmod u+x setup.sh

# Run the installer
./setup.sh # Select option 1 or 3
```

The script will guide you through the installation process and provide options for:
- Installing the DKMS drivers (it will remove legacy driver first if installed)
- Uninstalling existing drivers
- Reinstalling or updating drivers while preserving installed kernel releases
- Checking service status

The menu, Make targets and shell scripts check that the state service stopped cleanly before unloading the driver. On installation they verify that the driver bound to the `acer-wmi` platform device and the service started before updating boot files. Optional features such as keyboard lighting are independent of this check.

### Method 2: Manual Installation

Run these commands from the project root for a fresh installation.

1. **Stage and register the module with DKMS**

   ```bash
   sudo make dkms-add
   ```

   This installs only the required source and build files with root ownership under `/usr/src/linuwu_sense-1.0`. Adding a checkout directly can preserve user ownership of scripts used for future privileged rebuilds.

   Reinstallation recognizes `linuwu-sense` (0.1.0, 1.0, 1.0.0, 25.701) and `linuwu_sense` (1.0, 6.13). Unsupported registrations or invalid source links stop installation and removal for inspection. It replaces registered sources with root-owned files before retiring old registrations. If a source directory has no matching registration, inspect it and move it aside manually. The installer will leave it alone.

2. **Install the module:**
   ```bash
   sudo dkms install -m linuwu_sense -v 1.0
   ```

3. **Unload the stock driver and load the new one:**

   _It is safe to do it first, if the computer freezes or crash, rebooting will not load the driver automatically yet._
   ```bash
   sudo modprobe -r acer_wmi
   sudo modprobe linuwu_sense
   ```

4. **Configure automatic load the module on boot:**
   ```bash
   # Blacklist the stock driver
   echo "blacklist acer_wmi" | sudo tee /etc/modprobe.d/blacklist-acer_wmi.conf
   
   # Load the new driver
   echo "linuwu_sense" | sudo tee /etc/modules-load.d/linuwu_sense.conf
   ```

5. **Install the service:**
   ```bash
   # Install the state helper and unit
   sudo make install-state

   # Apply changes to systemd
   sudo systemctl daemon-reload

   # Enable and start the service
   sudo systemctl enable linuwu_sense.service
   sudo systemctl start linuwu_sense.service
   ```

### Verification

After installation, verify that the driver is loaded:

```bash
# Check if the module is loaded
lsmod | grep linuwu_sense

# Check service status
systemctl status linuwu_sense.service
```

## Uninstallation

To uninstall the drivers:

1. **Using the script:**
   ```bash
   ./setup.sh # Select option 2 (Uninstall)
   ```

2. **Manual uninstallation:**
   ```bash
   # Stop and disable the service
   sudo systemctl stop linuwu_sense.service
   sudo systemctl disable linuwu_sense.service

   # Remove the module from DKMS from the project root
   sudo make dkms-remove

   # Remove installed files
   sudo rm -f /usr/local/lib/linuwu-sense/state.py
   sudo rm -f /etc/modprobe.d/blacklist-acer_wmi.conf
   sudo rm -f /etc/modules-load.d/linuwu_sense.conf
   sudo rm -f /etc/systemd/system/linuwu_sense.service

   # Apply changes to systemd
   sudo systemctl daemon-reload
   
   # Unload then load the stock driver
   sudo modprobe -r linuwu_sense
   sudo modprobe acer_wmi
   ```

## Troubleshooting

If you encounter issues:
1. Check that `dkms` is installed: `sudo apt install dkms` (Ubuntu/Debian)
2. Ensure you're running `setup.sh` with root privileges
3. Review the installer script output for specific error messages
4. Check DKMS modules status with `dkms status`
5. Check the service logs: `journalctl -u linuwu_sense.service`

If saving settings fails, the installer stops before unloading the driver. Record any unsaved settings and resolve the service error before clearing its failed state with `sudo systemctl reset-failed linuwu_sense.service`. Starting the service again can restore older settings. If live driver recovery is incomplete, check the loaded modules and the reported backup directory before rebooting.

## Multiple kernels

During an upgrade, `make dkms-add` checks the headers for every kernel with an installed Linuwu Sense module before removing any registration. If headers are missing, install the matching headers and retry. The installer rebuilds each previously installed release and reports a recovery command for any failed build. Only the running kernel gets a live driver reload.

Before removing registrations, the installer saves the installed modules and DKMS build records for each release. Full installs keep the running kernel's backup through driver binding, service startup and boot configuration. On failure the installer restores affected builds and runs `depmod` before reloading the previous driver. Successful upgrades on other kernels stay in place. If recovery fails, inspect the reported backup directory before rebooting.

Retry with `sudo make install`. The installer records the original releases in `/var/lib/dkms/.linuwu_sense-pending` and clears the list after a successful migration or explicit removal, even when no registration remains.

For a kernel that did not have this driver installed, replace `<kernel_version>` with its release and run the following command.

```bash
sudo dkms install linuwu_sense/1.0 -k <kernel_version>
```

***
For more information about DKMS, refer to [dkms(8)](https://linux.die.net/man/8/dkms).
