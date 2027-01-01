#!/usr/bin/env bash

set -euo pipefail

# Change to script directory
cd "$(dirname "$0")"

# Locate fastboot
FASTBOOT="Platform-Tools/fastboot"
if [[ ! -x "$FASTBOOT" ]]; then
  if command -v fastboot >/dev/null 2>&1; then
    FASTBOOT="$(command -v fastboot)"
  else
    echo "\"$FASTBOOT\" not found and no fastboot in \$PATH."
    read -rp "Press Enter to exit..." _
    exit 1
  fi
fi

echo "**********************************************************************"
echo
echo "                Oneplus 12 - COS Regional Flasher"
echo "              Packaged by docnok63, Jonas Salo and Daniel"
echo "         script inspired by FTH PHONE 1902 and Venkay"
echo "              OP12 adaptation by kpgc10kai"
echo
echo "************************      START FLASH     ************************"

###############################################################################
# Flash the fastboot images first (from COS_FILES_HERE)
###############################################################################

"$FASTBOOT" flash boot_a          COS_FILES_HERE/boot.img
"$FASTBOOT" flash boot_b          COS_FILES_HERE/boot.img
"$FASTBOOT" flash dtbo_a          COS_FILES_HERE/dtbo.img
"$FASTBOOT" flash dtbo_b          COS_FILES_HERE/dtbo.img
"$FASTBOOT" flash init_boot_a     COS_FILES_HERE/init_boot.img
"$FASTBOOT" flash init_boot_b     COS_FILES_HERE/init_boot.img
"$FASTBOOT" flash modem_a         COS_FILES_HERE/modem.img
"$FASTBOOT" flash modem_b         COS_FILES_HERE/modem.img
"$FASTBOOT" flash recovery_a      COS_FILES_HERE/recovery.img
"$FASTBOOT" flash recovery_b      COS_FILES_HERE/recovery.img
"$FASTBOOT" flash vbmeta_a        COS_FILES_HERE/vbmeta.img
"$FASTBOOT" flash vbmeta_b        COS_FILES_HERE/vbmeta.img
"$FASTBOOT" flash vbmeta_system_a COS_FILES_HERE/vbmeta_system.img
"$FASTBOOT" flash vbmeta_system_b COS_FILES_HERE/vbmeta_system.img
"$FASTBOOT" flash vbmeta_vendor_a COS_FILES_HERE/vbmeta_vendor.img
"$FASTBOOT" flash vbmeta_vendor_b COS_FILES_HERE/vbmeta_vendor.img
"$FASTBOOT" flash vendor_boot_a   COS_FILES_HERE/vendor_boot.img
"$FASTBOOT" flash vendor_boot_b   COS_FILES_HERE/vendor_boot.img

###############################################################################
# super.img handling
###############################################################################

if [[ -f super.img ]]; then
  "$FASTBOOT" flash super super.img
fi

###############################################################################
# Reboot to fastbootd
###############################################################################

echo "  *******************      REBOOTING TO FASTBOOTD     *******************"
"$FASTBOOT" reboot fastboot
echo "  #################################"
echo "  #     Hit English on Phone      #"
echo "  #################################"
read -rp "Once the phone is in fastbootd, press Enter to continue..." _

###############################################################################
# Flash remaining .img files in COS_FILES_HERE (excluding the ones above)
###############################################################################

EXCLUDED_IMAGES=(
  abl.img
  abl_16.0.3.500.img
  boot.img
  dtbo.img
  init_boot.img
  modem.img
  recovery.img
  vbmeta.img
  vbmeta_system.img
  vbmeta_vendor.img
  vendor_boot.img
  my_bigball.img
  my_carrier.img
  my_company.img
  my_engineering.img
  my_heytap.img
  my_manifest.img
  my_preload.img
  my_product.img
  my_region.img
  my_stock.img
  odm.img
  product.img
  system.img
  system_dlkm.img

  system_ext.img
  vendor.img
  vendor_dlkm.img
)

should_skip() {
  local name=$1
  for ex in "${EXCLUDED_IMAGES[@]}"; do
    if [[ "$name" == "$ex" ]]; then
      return 0
    fi
  done
  return 1
}

# Loop through all .img files in COS_FILES_HERE but skip excluded images
for img in COS_FILES_HERE/*.img; do
  [[ -e "$img" ]] || continue
  basename_img="$(basename "$img")"
  if should_skip "$basename_img"; then
    continue
  fi
  part="${basename_img%.img}"
  echo "Flashing ${part}..."
  "$FASTBOOT" flash --slot=all "$part" "$img"
done

###############################################################################
# Bootloader access
###############################################################################

read -rp "Keep bootloader access by flashing ABL 16.0.3.500? (y/N): " ans

case "$ans" in
  [yY]*)
    echo "********************* FLASHING ABL 16.0.3.500 ************************"
    "$FASTBOOT" flash --slot=all abl ABL_FILES_HERE/abl_16.0.3.500.img
    ;;
  *)
    echo "********************* FLASHING STOCK ABL ************************"
    "$FASTBOOT" flash --slot=all abl COS_FILES_HERE/abl.img
    ;;
esac

###############################################################################
# Logical partitions handling when super.img is NOT used
###############################################################################

PARTITIONS=(
  my_bigball
  my_carrier
  my_engineering
  my_heytap
  my_manifest
  my_product
  my_region
  my_stock
  odm
  product
  system
  system_dlkm
  system_ext
  vendor
  vendor_dlkm
  my_company
  my_preload
)

# Delete, create & flash logical partitions
if [[ ! -f super.img ]]; then
  for p in "${PARTITIONS[@]}"; do
    "$FASTBOOT" delete-logical-partition "${p}_a"
    "$FASTBOOT" delete-logical-partition "${p}_b"
    "$FASTBOOT" delete-logical-partition "${p}_a-cow"
    "$FASTBOOT" delete-logical-partition "${p}_b-cow"

    "$FASTBOOT" create-logical-partition "${p}_a" 1
    "$FASTBOOT" create-logical-partition "${p}_b" 1
    "$FASTBOOT" flash "${p}_a" "COS_FILES_HERE/${p}.img"
  done
fi

###############################################################################
# Chinese bloat?
###############################################################################

read -rp "Do you want full chinese bloat? (y/N): " ans

case "$ans" in
  [yY]*)
    echo "********************* CHINESE BLOAT ALREADY FLASHED **************************"
    echo "********* Keeping bloated my_preload, Press Enter to continue *********"
    read -r _
    ;;
  *)
    echo "****************** FLASHING OOS .305 my_preload ******************"
    "$FASTBOOT" delete-logical-partition my_preload_a
    "$FASTBOOT" delete-logical-partition my_preload_b
    "$FASTBOOT" delete-logical-partition my_preload_a-cow
    "$FASTBOOT" delete-logical-partition my_preload_b-cow
    "$FASTBOOT" create-logical-partition my_preload_a 1
    "$FASTBOOT" create-logical-partition my_preload_b 1
    "$FASTBOOT" flash my_preload_a OOS_FILES_HERE/my_preload.img
    echo "********* Debloat image flashed, Press Enter to continue *********"
    read -r _
    ;;
esac

###############################################################################
# Change active slot to a
###############################################################################

"$FASTBOOT" --set-active=a
"$FASTBOOT" reboot fastboot

###############################################################################
# Final messages / wipe decisions
###############################################################################

echo "********************** CHECK ABOVE FOR ERRORS **************************"
echo "************** IF ERRORS, DO NOT BOOT INTO SYSTEM **********************"

read -rp "Do you want to wipe data? (y/N): " ans
case "$ans" in
  [yY]*)
    echo "****************** FLASHING COMPLETE *****************"
    echo "Wipe data by tapping Format Data on the screen, enter the code, and press format data."
    echo "Phone will automatically reboot into Android after wipe is done."
    read -rp "Press Enter when you're done..." _
    exit 0
    ;;
  *)
    echo "*********************** NO NEED TO WIPE DATA ****************************"
    read -rp "Flashing complete. Press Enter to reboot the phone to Android..." _
    "$FASTBOOT" reboot
    exit 0
    ;;
esac
