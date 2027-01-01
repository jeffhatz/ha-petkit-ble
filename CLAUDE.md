# CLAUDE.md

**Claude Code Instructions for PetKit BLE Integration**

This file provides comprehensive guidance for Claude Code (claude.ai/code) when working with this repository. Follow these instructions exactly to maintain consistency and quality.

## Project Overview

PetkitW5BLEMQTT is a Python library for controlling Petkit W5 series water fountains via Bluetooth Low Energy (BLE). The library enables local control without cloud dependencies.

## Core Architecture

### Main Components

- **Manager** (`main.py`): Orchestrates the entire system, handles argument parsing, and coordinates BLE operations
- **BLEManager** (`ble_manager.py`): Manages Bluetooth Low Energy connections, device scanning, and message queuing
- **Device** (`device.py`): State management with status, config, and info properties; handles device attributes and settings
- **Commands** (`commands.py`): Device command interface for initialization, control operations, and data retrieval
- **EventHandlers** (`event_handlers.py`): Processes BLE notifications and updates device state
- **Parsers** (`parsers.py`): Data parsing utilities for BLE message interpretation
- **Utils** (`utils.py`): Utility functions for data processing and conversion

### Key Design Patterns

**Async/Await Architecture**: All BLE operations are asynchronous using asyncio
**State Management**: Device state is centralized in the Device class with property-based access
**Message Queuing**: BLE operations use an asyncio.Queue for ordered message processing
**Event-Driven**: Uses event handlers to process BLE notifications and update device state
**Dependency Injection**: Components receive their dependencies through constructor parameters

### Communication Flow

1. BLEManager scans for Petkit devices (W4, W5, CTW2 series)
2. Manager establishes BLE connection and initializes device
3. Commands class handles device initialization and data retrieval
4. EventHandlers processes incoming BLE notifications and updates device state
5. Continuous heartbeat maintains BLE connection

## Development Commands

### Running the Application

```bash
# Basic BLE operation
python main.py --address "A1:B2:C3:D4:E5:F6"

# With debug logging
python main.py --address "A1:B2:C3:D4:E5:F6" --logging_level "DEBUG"
```

### Installing Dependencies

```bash
# Install required packages
pip install -r PetkitW5BLEMQTT/requirements.txt

# Or install specific dependencies
pip install bleak>=1.0.1
```

## Release Management

### 🚀 Automated Release Process

**CRITICAL**: Always use the automated release script (`./release.sh`) for ALL releases. Never manually edit version numbers in `manifest.json` - the script sets it before tagging, and the release workflow fails if the tag and `manifest.json` disagree.

#### 📋 Quick Reference

```bash
# Most common usage (interactive)
./release.sh                    # Patch version increment with prompts
./release.sh minor              # Minor version increment with prompts

# Automated usage (no prompts - ideal for scripts)
./release.sh -y                                 # Quick patch release
./release.sh -y minor "Add device support"      # Minor release with message
./release.sh --yes major "Breaking changes"     # Major release with message

# Testing (dry run)
./release.sh --dry-run minor                    # See what would happen
./release.sh -n -y v1.0.0                      # Test specific version

# Custom versions
./release.sh -y v2.1.0 "Stable release"        # Set specific version
./release.sh -y 1.0.0                          # Version without 'v' prefix

# Help
./release.sh --help                            # Show detailed usage
```

#### 🎯 Semantic Versioning Guide

| Version Type | When to Use | Example | Command |
|--------------|-------------|---------|----------|
| **Patch** (0.0.x) | Bug fixes, small improvements | 0.1.38 → 0.1.39 | `./release.sh` or `./release.sh patch` |
| **Minor** (0.x.0) | New features, enhancements | 0.1.38 → 0.2.0 | `./release.sh minor` |
| **Major** (x.0.0) | Breaking changes, major refactors | 0.1.38 → 1.0.0 | `./release.sh major` |
| **Custom** | Specific version requirement | 0.1.38 → 2.5.1 | `./release.sh v2.5.1` |

#### ⚙️ What the Script Does Automatically

1. **🔍 Environment Validation**
   - Verifies git repository and required files
   - Checks for required commands (git, python3)
   - Validates manifest.json exists

2. **🔄 Remote Synchronization** 
   - Fetches latest changes from remote
   - Automatically pulls and rebases if needed
   - Stashes/restores local changes safely

3. **📦 Version Management**
   - Increments version according to semantic versioning
   - Validates version doesn't already exist
   - Prevents duplicate or invalid versions

4. **💾 Git Operations**
   - Stages ALL uncommitted changes
   - Creates semantic commit messages
   - Pushes commits to main branch
   - Creates and pushes annotated version tags with automatic conflict resolution

5. **🏷️ Smart Tag Management**
   - Automatically detects existing local and remote tags
   - Cleans up conflicting tags without user intervention
   - Provides clear feedback on tag operations
   - Ensures clean tag creation every time

6. **🤖 Workflow Automation**
   - Sets `manifest.json` to the new version before committing
   - Tag push triggers `.github/workflows/release.yml` (no secrets needed)
   - Creates a GitHub release with generated notes; HACS lists releases under "Need a different version?"
   - Tags with a suffix (e.g. `v0.3.3-beta.1`) become pre-releases, for testing a branch through HACS

#### 🛡️ Built-in Safety Features

- **Comprehensive error messages** with suggested fixes
- **Dry-run mode** to test changes without executing
- **Automatic conflict resolution** with stash/restore
- **Smart tag cleanup** automatically handles existing tag conflicts
- **Version validation** to prevent duplicates
- **Recovery instructions** when operations fail
- **Environment checks** before starting
- **Graceful failure** with cleanup

### ⚠️ Manual Release Commands (EMERGENCY ONLY)

**WARNING**: Only use manual commands if the release script completely fails and cannot be fixed.

```bash
# EMERGENCY manual process (avoid if possible)
git add -A
git commit -m "chore: emergency release - v0.1.41"
git push origin main
git tag -a v0.1.41 -m "Emergency release v0.1.41"
git push origin v0.1.41
# Note: set manifest.json's version to match the tag first, or the release workflow fails
```

#### 🔧 Troubleshooting Release Script

If the release script fails, try these steps:

```bash
# 1. Check environment and permissions
./release.sh --help                    # Verify script works
git status                              # Check repository state
git remote -v                          # Verify remote access

# 2. Test with dry run
./release.sh --dry-run patch           # Test without changes

# 3. Manual git operations if needed
git fetch origin main                  # Update remote info
git pull --rebase origin main          # Sync with remote
git push origin main                   # Test push access

# 4. Reset if stuck
git stash                              # Save local changes
git reset --hard origin/main           # Reset to remote state
git stash pop                          # Restore changes
```

#### 📚 Additional Resources

- **Detailed Guide**: See [RELEASE_AUTOMATION.md](RELEASE_AUTOMATION.md)
- **Testing Guide**: See [.github/RELEASE_TESTING.md](.github/RELEASE_TESTING.md)
- **Workflow Details**: See [.github/workflows/release.yml](.github/workflows/release.yml)

### System Service Setup

The project includes a systemd service file (`petkitW5BLEMQTT.service`) for running as a system daemon. Note: This service file contains outdated MQTT parameters and should be updated for BLE-only operation.

## Key Technical Details

### BLE Communication

- Uses UUIDs from Constants class for read/write operations
- Implements custom message queuing for reliable BLE communication
- Handles device discovery by filtering for Petkit device names
- Maintains persistent connection with heartbeat mechanism

### Device State Management

Device class manages three categories of state:
- **Status**: Real-time device metrics (battery, warnings, runtime, etc.)
- **Config**: Device settings (smart mode timings, LED settings, DND settings)
- **Info**: Device information (firmware, serial, product name)

### Data Processing

- Processes BLE notifications through EventHandlers
- Updates device state automatically based on parsed data
- Maintains device status, configuration, and info properties
- Supports device control through Commands interface

### Error Handling & Reconnection

These apply to the Home Assistant integration (`coordinator.py`); the standalone library still holds its connection open.

- **Short visits, not a held connection**: connect, sign in, read, disconnect. Reconnecting constantly starves other devices on the same Bluetooth proxy
- **Sign in on every connection** (CMD 213 if the id is unknown, then 73 and 84). Without it the fountain ignores requests and hangs up after a second or two
- **Read with CMD 210** (state) and 211 (settings). CMD 230 is pushed by the fountain; what we send is only its acknowledgement
- **Check interval**: 60 minutes by default (`check_interval` option, in minutes)
- **Retries after a failed check**: 15s → 30s → 1m → 2m → 5m → 15m, never longer than the interval.
- **Controls** make their own visit: read current settings, send the change, read back
- **Stale data**: the last reading is kept for three intervals (at least 6 hours), then entities become unavailable

## Important Notes & Limitations

### ⚠️ Current Limitations
- **Device compatibility**: Only tested with Petkit Eversweet 2 Solo
- **Device ID/secret**: Uses hardcoded values (device-specific implementation needed)
- **Scheduling features**: Do Not Disturb and Lights Out scheduling not yet supported
- **App interference**: Using CMD 73 may interfere with official Petkit app communication

### ✅ What Works Well
- **BLE-only operation**: No cloud dependencies, fully local control
- **Proxy-friendly**: Connects briefly on a schedule and releases the proxy
- **Home Assistant integration**: Full HA entity and service support
- **Scheduled updates**: Hourly status checks by default, controls on demand
- **Automated releases**: Complete CI/CD pipeline with version management

### 🔄 Migration Notes
- **MQTT removed**: Library now provides BLE-only control
- **Legacy service files**: systemd service file contains outdated MQTT parameters
- **Version management**: Always use `./release.sh` - never edit manifest.json manually

## Project Structure

### 📁 Core Files
```
├── custom_components/petkit_ble/     # Home Assistant integration
│   ├── __init__.py                   # Integration setup
│   ├── manifest.json                 # Integration metadata (version set by release.sh)
│   ├── coordinator.py                # Data coordinator with scheduled checks
│   ├── ha_bluetooth_adapter.py       # HA Bluetooth integration
│   └── [sensors, switches, etc.]     # HA entity implementations
├── PetkitW5BLEMQTT/                  # Core BLE library
│   ├── main.py                       # Entry point and orchestrator
│   ├── ble_manager.py                # BLE connection management
│   ├── device.py                     # Device state management
│   ├── commands.py                   # Device command interface
│   ├── event_handlers.py             # BLE notification processing
│   └── [parsers, utils, constants]   # Support modules
└── release.sh                        # Automated release script
```

### 🔧 Release & CI/CD Files
```
├── .github/workflows/release.yml     # GitHub Actions workflow
├── .github/update-manifest-version.py# Version update script
├── .github/test-*.sh                 # Testing scripts
├── release.sh                        # Main release automation
├── RELEASE_AUTOMATION.md             # Release guide
└── CLAUDE.md                         # This file - Claude instructions
```

### 📦 Dependencies
- **Minimal runtime**: `bleak>=1.0.1`, `bleak-retry-connector>=3.0.0`
- **Development**: Standard Python tools (git, python3)
- **Testing**: Optional `act` for local workflow testing
- **No test suite**: Currently manual testing only