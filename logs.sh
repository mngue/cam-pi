#!/bin/bash

SERVICE_NAME="catcam"
sudo journalctl -u "$SERVICE_NAME" -f --no-pager
