#!/bin/bash

set -e

sudo pip install -r requirements.txt

git lfs install
prek install

git config lfs.https://git.sit.fraunhofer.de/pip_packages/svdmap.git/info/lfs.locksverify true
git lfs pull
