import os
import csv
import boto3
import botocore
import argparse
import json
import logging
import pandas as pd
import subprocess
from datetime import datetime
from ftplib import FTP_TLS
import augmente.upload_dataeco as up
import utils
from utils import Paths

logger = logging.getLogger("main.utils")
logger.setLevel(logging.DEBUG)

ACCESS_KEY = os.environ.get("ACCESS_KEY")
SECRET_KEY = os.environ.get("SECRET_KEY")
USER = os.environ.get("USER_SAAGIE")
PASSWORD = os.environ.get("PASSWORD_SAAGIE")
ENDPOINT_S3 = os.environ.get("ENDPOINT_S3")
PROJECT_NAME = os.environ.get("PROJECT_NAME")
BUCKET_NAME = os.environ.get("BUCKET_NAME")
REGION_NAME = os.environ.get("REGION_NAME") 

USER_DATAECO = os.environ.get("DECP_USER_DATAECO")
PWD_DATAECO = os.environ.get("DECP_PWD_DATAECO")
HOST_DATAECO = os.environ.get("DECP_HOST_DATAECO")
                            
s3 = boto3.resource(service_name='s3',
                    aws_access_key_id=ACCESS_KEY,
                    aws_secret_access_key=SECRET_KEY,
                    region_name=REGION_NAME,
                    endpoint_url="https://" + str(ENDPOINT_S3)
                    )
logger = logging.getLogger("main.utils")
logger.setLevel(logging.DEBUG)

# Parseur d'arguments centralisé dans utils/cli.py (conservé ici pour les appels existants)
from utils.cli import parse_args  # noqa: F401

# Ne pas parser les arguments au niveau module pour éviter les conflits avec uvicorn
# args = parse_args()

logger.info(f"Le nom du Bucket utilisé est : {BUCKET_NAME}")

def save_csv(df: pd.DataFrame, file_name: str):
    """
    Cette fonction permet de sauvegarder un dataframe en csv

    Arguments
    -------------
    df : dataframe à sauvegarder
    file_name : nom du fichier à sauvegarder
    """
    path = Paths.DATA_ECLATEES_DIR

    os.makedirs(path, exist_ok=True)

    df.to_csv(os.path.join(path, file_name), index=False, sep=";")
    return None

def download_file(file_name_s3: str, file_name_local: str, verbose=False):
    """
    Cette fonction charge un fichiers de s3.

    Arguments
    -------------
    (file_name_s3) Le nom du fichier à traiter sur s3
    (file_name_local) Le nom à donner au fichier en local
    """
    bucket = s3.Bucket(BUCKET_NAME)
    path, filename = os.path.split(
        file_name_local)  # On télécharge d'abord à la racine du répertoire courant. Puis on déplace. Sinon erreur s3.
    if verbose:
        logging.info(f"Fichier {file_name_s3} téléchargé vers {filename}")
    bucket.download_file(file_name_s3, filename)
    if "/" in file_name_local:
        if not (os.path.exists(path)):  # Si le chemin data n'existe pas (dans le cas de la CI et de Saagie)
            os.mkdir(path)
        os.replace(filename, os.path.join(path, filename))
        if verbose:
            logging.info(f"fichier{filename} déplacé vers {os.path.join(path, filename)}")
    return None

def download_file(file_name:str):
    pass 

def export_file_csv(path_file_to_upload_csv:str,  data_format:str, local:bool=True):
    if not local:
        logger.info(f"Open connection with ftp via bash lftp to download {path_file_to_upload_csv} in subdirectory {data_format}")
        #bash_cmd = [f" ftp -u {USER_DATAECO}:{PWD_DATAECO} {HOST_DATAECO} -e 'set ftp:ssl-force true ; set ssl:verify-certificate false; quit'"] 
        bash_cmd = [f" lftp -u {USER_DATAECO}:{PWD_DATAECO} {HOST_DATAECO} -e 'set ftp:ssl-force true ; set ssl:verify-certificate false;cd decp; cd {data_format};put {path_file_to_upload_csv}; quit'"] # Je n'ai pas trouvé de biblio ftp python satisfaisante. Donc ce sera en bash
        logger.info(bash_cmd)
        subprocess.call(bash_cmd, shell=True)
        logger.info("Bash executed")
    else:
        logger.info(f"Open connection with ftp via ftplib to download {path_file_to_upload_csv} in subdirectory {data_format}")
        ftp = FTP_TLS(host=HOST_DATAECO, user=USER_DATAECO, passwd=PWD_DATAECO)
        ftp.cwd("decp")
        ftp.cwd(data_format)
        #ftp.retrlines('LIST')
        path, filename = os.path.split(path_file_to_upload_csv)
        fileObject = open(path_file_to_upload_csv, "rb");
        file2BeSavedAs = filename
        ftpCommand = "STOR %s"%file2BeSavedAs;
        ftpResponseMessage = ftp.storbinary(ftpCommand, fp=fileObject);
        logger.info(ftpResponseMessage)

def dataeco_files(ref_date) -> list:
    """Fichiers CSV data.eco d'un mois : (chemin relatif à Paths.RESULTS_DATA_ECO, répertoire distant)."""
    return [(f"marches-valides/marche-2022-{ref_date}.csv","decp/2022/"),
            (f"concessions-valides/concession-2022-{ref_date}.csv","decp/2022/"),
            (f"marches-invalides/marche-exclu-2022-{ref_date}.csv","decp/2022/"),
            (f"concessions-invalides/concession-exclu-2022-{ref_date}.csv","decp/2022/")]

def export_all_csv(ref_date,data_format:str = '2022', local:bool=True):
    #export_file_csv(f"data/marche_{data_format}.csv",data_format,local)
    #export_file_csv(f"data/marche_exclu_{data_format}.csv",data_format,local)
    #export_file_csv(f"data/concession_{data_format}.csv",data_format,local)
    #export_file_csv(f"data/concession_exclu_{data_format}.csv",data_format,local)

    maintenant = datetime.now()
    date = maintenant.strftime("%Y-%m-%d")

    if not local:
        for f in dataeco_files(ref_date):
            up.upload_dataeco(f[0],f[1])

    logger.info("csv généré(s) dans le dossier data")


# Garde-fou de l'envoi vers data.eco : un traitement lancé sur des données d'entrée partielles
# (decp-rama limité à quelques sources ou à quelques jours) produit des CSV presque vides qui
# remplaceraient les fichiers publiés. L'envoi est refusé si le nombre de lignes baisse de plus
# de 20 % par rapport au dernier envoi, ou s'il n'existe pas encore de référence.
SEUIL_ENVOI_DATAECO = 0.8
REFERENCE_ENVOI_DATAECO = os.path.join(Paths.RESULTS_DATA_ECO, "reference_envoi_dataeco.json")

def count_dataeco_rows(ref_dates) -> dict:
    """Nombre de lignes (hors en-tête) des CSV data.eco des mois donnés, valides et exclus confondus."""
    csv.field_size_limit(2**31 - 1)
    counts = {"marches": 0, "concessions": 0}
    for ref_date in ref_dates:
        for relative_path, _ in dataeco_files(ref_date):
            path = os.path.join(Paths.RESULTS_DATA_ECO, relative_path)
            if os.path.isfile(path):
                with open(path, encoding="utf-8", newline="") as f:
                    nb = max(sum(1 for _ in csv.reader(f, delimiter=";")) - 1, 0)
                counts["marches" if relative_path.startswith("marches") else "concessions"] += nb
    return counts

def check_dataeco_upload(counts: dict, force: bool) -> bool:
    """Garde-fou : True si les CSV peuvent être envoyés vers data.eco."""
    reference = None
    if os.path.isfile(REFERENCE_ENVOI_DATAECO):
        with open(REFERENCE_ENVOI_DATAECO, encoding="utf-8") as f:
            reference = json.load(f)
    logger.info(f"Garde-fou data.eco : {counts['marches']} lignes de marchés et {counts['concessions']} lignes de concessions à envoyer"
                + (f" (dernier envoi du {reference.get('date')} : {reference.get('marches')} et {reference.get('concessions')})" if reference else ""))
    if force:
        logger.warning("Garde-fou data.eco : envoi forcé (option -F)")
        return True
    if reference is None:
        logger.error(f"Garde-fou data.eco : aucune référence de dernier envoi ({REFERENCE_ENVOI_DATAECO}), envoi annulé. "
                     "Relancer avec l'option -F après avoir vérifié que les données d'entrée sont complètes.")
        return False
    accepte = True
    for kind in ("marches", "concessions"):
        ref = reference.get(kind, 0)
        if ref > 0 and counts[kind] < SEUIL_ENVOI_DATAECO * ref:
            logger.error(f"Garde-fou data.eco : {counts[kind]} lignes de {kind} contre {ref} lors du dernier envoi "
                         f"(-{(1 - counts[kind] / ref) * 100:.0f} %), envoi annulé. "
                         "Données d'entrée partielles ? Relancer avec l'option -F pour forcer l'envoi.")
            accepte = False
    return accepte

def export_all_months_csv(ref_dates, data_format: str = '2022', force: bool = False) -> bool:
    """Envoie vers data.eco les CSV de tous les mois traités, si le garde-fou l'accepte."""
    counts = count_dataeco_rows(ref_dates)
    if not check_dataeco_upload(counts, force):
        return False
    for ref_date in ref_dates:
        export_all_csv(ref_date, data_format, False)
    with open(REFERENCE_ENVOI_DATAECO, "w", encoding="utf-8") as f:
        json.dump(dict(counts, date=datetime.now().strftime("%Y-%m-%d %H:%M:%S")), f, ensure_ascii=False, indent=2)
    return True
