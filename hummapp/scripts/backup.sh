#!/bin/bash
# ==============================================================================
# HummAPP - Synology NAS Turvallinen Varmuuskopiointiskripti
#
# Tämä skripti hyödyntää SQLite3:n online-backup -toimintoa (.backup),
# joka takaa eheän varmuuskopion myös silloin, kun tietokanta on aktiivisessa
# käytössä ja WAL-tilassa (Write-Ahead Logging).
# Älä koskaan kopioi lennossa suoraan pelkkää hummapp.db -tiedostoa!
# ==============================================================================

set -euo pipefail

# Asetukset (kontin sisäiset tai NASin paikalliset polut)
DB_PATH="${DATABASE_PATH:-/data/hummapp.db}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="${BACKUP_DIR}/hummapp_backup_${TIMESTAMP}.db"
LOG_TAG="[HummAPP-Backup]"

echo "${LOG_TAG} Aloitetaan tietokannan varmuuskopiointi: $(date)"

# Varmista kohdehakemisto
mkdir -p "${BACKUP_DIR}"

if [ ! -f "${DB_PATH}" ]; then
    echo "${LOG_TAG} VIRHE: Tietokantatiedostoa ${DB_PATH} ei löydy!" >&2
    exit 1
fi

# Suorita turvallinen SQLite online-backup
echo "${LOG_TAG} Suoritetaan SQLite online-varmuuskopio kohteeseen: ${BACKUP_FILE}"
sqlite3 "${DB_PATH}" ".backup '${BACKUP_FILE}'"

# Pakkaa varmuuskopiotiedosto tilan säästämiseksi
echo "${LOG_TAG} Pakataan varmuuskopio gzip-muotoon..."
gzip -f "${BACKUP_FILE}"

FINAL_BACKUP="${BACKUP_FILE}.gz"
BACKUP_SIZE=$(ls -lh "${FINAL_BACKUP}" | awk '{print $5}')
echo "${LOG_TAG} Varmuuskopiointi onnistui: ${FINAL_BACKUP} (Koko: ${BACKUP_SIZE})"

# Liikeanalyysien PDF-raportit ovat tavallisia tiedostoja tietokannan ulkopuolella
ANALYSIS_DIR="${ANALYSIS_FILES_PATH:-/data/analyses}"
if [ -d "${ANALYSIS_DIR}" ] && [ -n "$(ls -A "${ANALYSIS_DIR}" 2>/dev/null)" ]; then
    ANALYSIS_BACKUP="${BACKUP_DIR}/hummapp_analyses_${TIMESTAMP}.tar.gz"
    echo "${LOG_TAG} Varmuuskopioidaan PDF-raportit: ${ANALYSIS_BACKUP}"
    tar -czf "${ANALYSIS_BACKUP}" -C "$(dirname "${ANALYSIS_DIR}")" "$(basename "${ANALYSIS_DIR}")"
fi

# Säilytyskäytäntö: Poista yli 30 päivää vanhat varmuuskopiot
echo "${LOG_TAG} Siivotaan yli 30 päivää vanhat kopiot..."
find "${BACKUP_DIR}" -name "hummapp_backup_*.db.gz" -type f -mtime +30 -delete || true
find "${BACKUP_DIR}" -name "hummapp_analyses_*.tar.gz" -type f -mtime +30 -delete || true

echo "${LOG_TAG} Valmis: $(date)"
