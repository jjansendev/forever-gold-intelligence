#!/bin/bash
# Removes the Gold Intel background service and app. Your data is kept.
LABEL="com.goldintel.server"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
rm -rf "/Applications/Gold Intel.app" "$HOME/Applications/Gold Intel.app"
echo "Gold Intel service and app removed."
echo "Your data is still in: $HOME/Library/Application Support/GoldIntel (delete it to remove everything)."
echo "The in-game addon is in your WoW _forever_/Interface/AddOns/GoldIntel folder."
read -r -p "Press Return to close." _
