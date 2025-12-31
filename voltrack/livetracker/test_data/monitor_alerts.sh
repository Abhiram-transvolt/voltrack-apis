#!/bin/bash
# Alert Metrics Monitoring Script
# This script provides real-time monitoring of alert generation and throttling

LOG_FILE="/home/anshit/voltrack_new/voltrack/livetracker/test_data/alert_metrics.log"

echo "=========================================="
echo "Alert Metrics Monitor"
echo "=========================================="
echo "Log File: $LOG_FILE"
echo ""
echo "Commands:"
echo "  1. View last entry:     tail -n 20 $LOG_FILE"
echo "  2. View all:            cat $LOG_FILE"
echo "  3. Monitor real-time:   tail -f $LOG_FILE"
echo "  4. Count entries:       grep -c 'Timestamp' $LOG_FILE"
echo ""
echo "=========================================="
echo "Latest Entry:"
echo "=========================================="
tail -n 20 "$LOG_FILE"
echo ""
echo "=========================================="
echo "Monitoring real-time updates (Ctrl+C to exit)..."
echo "=========================================="
tail -f "$LOG_FILE"
