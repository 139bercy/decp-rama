import json
import locale
import logging
import os
import psycopg2
import pandas as pd
from datetime import date
from dotenv import load_dotenv
from psycopg2 import sql
from psycopg2.extras import execute_values, Json
from os import environ as env

from utils.UtilsJson import UtilsJson

logging.getLogger('db').propagate = False
logger = logging.getLogger(__name__)
locale.setlocale(locale.LC_ALL, 'fr_FR.UTF-8')

# Classe d'accès à la base de données
# Défini la logique de dédoublonnage des données et l' ajout des enregistrements de marché et de concession 
class DbDecp:
    # Medsages d' erreur
    ERROR_MESSAGE_SESSION_BEGIN = "Une erreur s'est produite lors de la fermeture de la session"
    ERROR_MESSAGE_SESSION_END = "Une erreur s'est produite lors de la fermeture de la session"
    ERROR_MESSAGE_MARCHE = "Une erreur s'est produite lors de l' ajout du marché en base"
    ERROR_MESSAGE_CONCESSION = "Une erreur s'est produite lors de l' ajout de la concession en base"
    ERROR_MESSAGE_SOURCE = "Une erreur s'est produite lors de la recherche ou de l'ajout de la source"
    ERROR_MESSAGE_FILE = "Une erreur s'est produite lors de la recherche ou de l'ajout du fichier :"
    ERROR_MESSAGE_SESSION_ERROR = "Une erreur s'est produite lors de la recherche ou de l'ajout d'un élément du rapport':"
    ERROR_MESSAGE_STEP = "Une erreur s'est produite lors de la recherche ou de l'ajout de l'étape :"
    ERROR_MESSAGE_EXCLUSION = "Une erreur s'est produite lors de la recherche ou de l'ajout du type d'exclusion :"

    # Schémas des tables : le mode test utilise la même base que la production, avec un schéma dédié
    SCHEMA = "decp"
    SCHEMA_TEST = "decp_test"

    @staticmethod
    def db_name() -> str:
        """Nom de la base (identique en mode test, seul le schéma change)."""
        load_dotenv()
        return os.getenv("DECP.DB_NAME")

    @staticmethod
    def schema_name() -> str:
        """Schéma des tables : decp_test si le mode test (-t) est actif, sinon decp."""
        return DbDecp.SCHEMA_TEST if os.getenv("DECP_TEST_MODE") == "1" else DbDecp.SCHEMA

    # Constructeur
    def __init__(self):
        # Chargement des variables d'environnement depuis le fichier .env
        load_dotenv()

        # Schéma utilisé par toutes les requêtes de cette instance
        self.schema = DbDecp.schema_name()

        # Open database connection
        self.connection = psycopg2.connect(
            dbname=DbDecp.db_name(),
            user=os.getenv('DECP.DB_USER'),
            password=os.getenv('DECP.DB_PASSWORD'),
            host=os.getenv('DECP.DB_HOST', 'localhost'),
            port=os.getenv('DECP.DB_PORT', '5432')
        )

    # Gestion des sessions

    def add_session(self,session_name:str):
        """
        Ajoute une entrée dans la table session.
        :return: session_id de l'exécution applicative en cours
        """
        session_id = None
        cursor = None
        try:
            # Connexion à la base de données
            cursor = self.connection.cursor()

            # Insertion du nouvel enregistrement de la session
            cursor.execute(f"INSERT INTO {self.schema}.session (session_id, name, begin_date) VALUES (nextval('{self.schema}.s_session'), %s, NOW()) RETURNING session_id", (session_name,))
            session_id = cursor.fetchone()[0]  # Récupère le nouveau step_id

            # Commit des changements
            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_SESSION_BEGIN, e)
        finally:
            # Fermeture de la connexion
            if cursor is not None:
                cursor.close()
            
        return session_id

    def end_session(self,session_id:int,message:str):
        """
        Ajoute la date de fin à l' enregistrement de la session (par son session_id) dans la table session.
        :return: session_id de l'étape
        """
        cursor = None
        try:
            # Connexion à la base de données
            cursor = self.connection.cursor()

            cursor.execute(f"UPDATE {self.schema}.session SET message=%s, end_date = NOW() WHERE session_id = %s RETURNING session_id", (message,session_id,))
            session_id = cursor.fetchone()[0]  # Récupère le nouveau step_id

            # Commit des changements
            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_SESSION_END, e)
        finally:
            # Fermeture de la connexion
            if cursor is not None:
                cursor.close()
            
        return session_id

    # Gestion des sources et fichiers sources

    def find_or_add_source(self, source_name:str, dataset_id:str):
        """
        Recherche une source par son nom et l'ajoute si elle n'existe pas.
        :param source_id: INT8, identifiant de la source
        :param nb: INT8, Nombre d'enregistrement dans la source
        :return: source_id id de l'enregistrement trouvé ou ajouté
        """
        source_id = None
        cursor = None
        try:
            cursor = self.connection.cursor()
            
            cursor.execute(f"SELECT source_id FROM {self.schema}.source WHERE nom = %s", (source_name,))
            result = cursor.fetchone()

            if result:
                source_id = result[0]
            else:
                cursor.execute(f"INSERT INTO {self.schema}.source (source_id, nom, dataset_id, date_creation) VALUES (nextval('{self.schema}.s_source'), %s, %s, NOW()) RETURNING source_id", (source_name,dataset_id))
                source_id = cursor.fetchone()[0]

            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_SOURCE, e)
        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return source_id

    def find_or_add_file(self, file_name:str, file_date:str, source_id:int, nb_marches, nb_concessions):
        """
        Recherche un fichier par son nom et sa source puis l'ajoute s'il n'existe pas.
        :param source_id: INT8, identifiant de la source
        :param nb: INT8, Nombre d'enregistrement dans la source
        :return: file_id id de l'enregistrement trouvé ou ajouté
        """
        file_id = None
        cursor = None
        try:
            cursor = self.connection.cursor()
            
            cursor.execute(f"SELECT file_id FROM {self.schema}.file WHERE nom = %s and source_id = %s and file_date = %s", (file_name,source_id,file_date))
            result = cursor.fetchone()

            if result:
                file_id = result[0]
            else:
                cursor.execute(f"INSERT INTO {self.schema}.file (file_id, nom, source_id, nb_marches, nb_concessions, file_date, date_creation) VALUES (nextval('{self.schema}.s_file'), %s, %s, %s, %s, %s, NOW()) RETURNING file_id", (file_name, source_id, nb_marches, nb_concessions,file_date))
                file_id = cursor.fetchone()[0]

            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_FILE, e)
        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return file_id


    def update_file(self, file_id:int, nb_marches_valides:int, nb_concessions_valides:int):
        """
        Recherche un fichier par son nom et sa source puis l'ajoute s'il n'existe pas.
        :param file_id: INT8, identifiant du fichier
        :param nb: INT8, Nombre d'enregistrement dans la source
        :return: file_id id de l'enregistrement trouvé ou ajouté
        """
        cursor = None
        try:
            cursor = self.connection.cursor()
            

            cursor.execute(f"UPDATE {self.schema}.file SET nb_marches_valides=%s, nb_concessions_valides=%s WHERE file_id=%s", (nb_marches_valides, nb_concessions_valides, file_id))

            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_FILE, e)
        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return file_id


    def add_file(self, file_name:str, source_id:int, nb_marches, nb_concessions):
        """
        Ajoute les information sur un fichier source.
        :file_name: str, nom du fichier
        :param source_id: INT8, identifiant de la source
        :param nb: INT8, Nombre d'enregistrement dans la source
        :return: file_id id de l'enregistrement trouvé ou ajouté
        """
        file_id = None
        cursor = None
        try:
            cursor = self.connection.cursor()
            
            cursor.execute(f"INSERT INTO {self.schema}.file (file_id, nom, source_id, nb_marches, nb_concessions, date_creation) VALUES (nextval('{self.schema}.s_file'), %s, %s, %s, %s, NOW()) RETURNING file_id", (file_name, source_id, nb_marches, nb_concessions))
            file_id = cursor.fetchone()[0]

            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_FILE, e)
        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return file_id

    # Gestion des marchés

    def add_marche(self, source_id, file_id, file_date, index, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, json_data):
        """
        Ajoute un marché si celui-ci n'existe pas déjà
        ou remplace un marché si celui-ci est retrouvé dans la table marché avec une date de
        publication maximale (modifications,acteSousTraitqnceModification) antérieure à celle du marché en entrée.
        Les données reçues sont comparées par leur hash (md5 de data_in) :
        - un marché strictement identique à celui déjà en base n'est ni réinséré ni mis en doublon ;
        - une version déjà présente dans marche_doublon n'y est pas ajoutée une seconde fois.
        :return: marche_id l'id de l'enregistrement ajouté ou déjà en base, 0 si le marché est écarté comme doublon
        """
        marche_id = None
        cursor = None
        data_in = json.dumps(json_data)
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

            # Hash du marché reçu (même expression que la colonne générée marche_doublon.data_in_hash)
            # et marché déjà en base pour la même clé, avec le hash de ses données
            cursor.execute(f"""
                SELECT h.data_in_hash, m.marche_id, m.max_date, LENGTH(m.titulaires), md5(m.data_in::text)
                FROM (SELECT md5(%s::jsonb::text) AS data_in_hash) h
                LEFT JOIN {self.schema}.marche m
                  ON m.id = %s AND m.acheteur = %s AND m.titulaire = %s AND m.date_notification = %s AND m.montant = %s
            """, (data_in, id, acheteur, titulaire, date_notification, montant,))
            data_in_hash, found_marche_id, found_max_date, found_titulaires_len, found_data_in_hash = cursor.fetchone()

            if found_marche_id is not None:
                if found_data_in_hash == data_in_hash:
                    # Marché strictement identique à celui déjà retenu (donnée renvoyée à l'identique par la source) :
                    # rien à écrire, l'id existant est renvoyé pour les mises à jour data_out / data_augmente
                    marche_id = found_marche_id

                # reprise globale >= si la date es la même on considère que le premier ibséré (cad le dernier en date de fichier) edt le bln, le reste est en doublon
                # au jour le jour >
                elif found_max_date is not None and (file_date<found_max_date or found_titulaires_len<len(titulaires)):
                    # Insérer le nouvel enregistrement directement dans les doublons, sauf si cette version y est déjà
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.marche_doublon (marche_doublon_id, source_id, file_id, indx, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, date_creation, data_in)
                        VALUES (nextval('{self.schema}.s_marche_doublon'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (data_in_hash) DO NOTHING;
                    """, (source_id, file_id, index, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, file_date, data_in))
                    marche_id = 0

                else:
                    # Déplacer l'enregistrement existant en doublon pour le remplacer, sauf si cette version y est déjà
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.marche_doublon (marche_doublon_id, marche_id, source_id, file_id, indx, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, date_creation, data_in, data_out, data_augmente, est_retenu)
                        SELECT nextval('{self.schema}.s_marche_doublon'), m.marche_id, m.source_id, m.file_id, m.indx, m.id, m.acheteur, m.titulaire, m.titulaires, m.date_notification, m.montant, m.objet, m.max_date, m.date_creation, m.data_in, m.data_out, m.data_augmente, m.est_retenu
                        FROM {self.schema}.marche m
                        WHERE (m.id = %s AND m.acheteur = %s AND m.titulaire = %s AND m.date_notification = %s AND m.montant = %s)
                        ON CONFLICT (data_in_hash) DO NOTHING
                    """, (id, acheteur, titulaire, date_notification, montant,))

                    # Suppression du doublon
                    cursor.execute(f"""
                        DELETE FROM {self.schema}.marche m
                        WHERE m.id = %s AND m.acheteur = %s AND m.titulaire = %s AND m.date_notification = %s AND m.montant = %s
                    """, (id, acheteur, titulaire, date_notification, montant,))

                    # Insérer le nouvel enregistrement
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.marche (marche_id, source_id, file_id, indx, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, date_creation, data_in)
                        VALUES (nextval('{self.schema}.s_marche'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id, acheteur, titulaire, date_notification, montant) 
                        DO NOTHING
                        RETURNING marche_id;
                    """, (source_id, file_id, index, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, file_date, data_in))
                    row = cursor.fetchone()
                    if row is None:
                        # L'ancien enregistrement vient d'être supprimé : un conflit ici est anormal,
                        # on annule tout pour ne pas le perdre (il n'existerait plus que dans marche_doublon)
                        raise RuntimeError(f"conflit inattendu lors du remplacement du marché {id}")
                    marche_id = row[0]
            else:
                # Insérer le nouvel enregistrement
                cursor.execute(f"""
                    INSERT INTO {self.schema}.marche (marche_id, source_id, file_id, indx, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, date_creation, data_in)
                    VALUES (nextval('{self.schema}.s_marche'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id, acheteur, titulaire, date_notification, montant) 
                    DO NOTHING
                    RETURNING marche_id;
                """, (source_id, file_id, index, id, acheteur, titulaire, titulaires, date_notification, montant, objet, max_date, file_date, data_in))
                row = cursor.fetchone()
                if row is None:
                    # ON CONFLICT DO NOTHING : le marché existe déjà, il est traité comme un doublon
                    logging.warning(f"Marché {id} (acheteur {acheteur}) déjà présent en base : non inséré, considéré comme doublon")
                    marche_id = 0
                else:
                    marche_id = row[0]

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"{self.ERROR_MESSAGE_MARCHE} (id {id}, acheteur {acheteur}) : {e}")
            marche_id = None
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return marche_id

    def update_marche(self, marche_id, json_data):
        cursor = None
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

           # Suppression du doublon
            cursor.execute(f"""
                UPDATE {self.schema}.marche
                SET data_out = %s
                WHERE marche_id = %s
            """, (json.dumps(json_data),marche_id,))

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"Erreur lors de l'ajout du marché en base: {e} ")
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

    def bulk_update_marche(self, pairs, chunk_size=10000):
        """
        pairs: list of (marche_id (int), data_augmente (dict))
        chunk_size: number of rows to insert per execute_values call
        """
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    # create temp table that will be dropped at commit
                    cur.execute("""
                        CREATE TEMP TABLE tmp_updates(
                            marche_id bigint PRIMARY KEY,
                            data_out jsonb
                        ) ON COMMIT DROP;
                    """)

                    insert_sql = "INSERT INTO tmp_updates (marche_id, data_out) VALUES %s"
                    # insert in chunks
                    for i in range(0, len(pairs), chunk_size):
                        chunk = pairs[i:i + chunk_size]
                        values = [(mid, Json(j)) for mid, j in chunk]
                        execute_values(cur, insert_sql, values, page_size=1000)

                    # single UPDATE joining the temp table, only where not already retained
                    cur.execute(f"""
                        UPDATE {self.schema}.marche
                        SET data_out = t.data_out
                        FROM tmp_updates t
                        WHERE marche.marche_id = t.marche_id
                        RETURNING marche.marche_id;
                    """)
                    updated = [r[0] for r in cur.fetchall()]
                    return updated
        finally:
            cur.close()

    def bulk_update_marche_augmente(self, pairs, chunk_size=10000):
        """
        pairs: list of (marche_id (int), data_augmente (dict))
        chunk_size: number of rows to insert per execute_values call
        """
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    # create temp table that will be dropped at commit
                    cur.execute("""
                        CREATE TEMP TABLE tmp_updates(
                            marche_id bigint PRIMARY KEY,
                            data_augmente jsonb
                        ) ON COMMIT DROP;
                    """)

                    insert_sql = "INSERT INTO tmp_updates (marche_id, data_augmente) VALUES %s"
                    # insert in chunks
                    for i in range(0, len(pairs), chunk_size):
                        chunk = pairs[i:i + chunk_size]
                        values = [(mid, Json(j)) for mid, j in chunk]
                        execute_values(cur, insert_sql, values, page_size=1000)

                    # single UPDATE joining the temp table, only where not already retained
                    cur.execute(f"""
                        UPDATE {self.schema}.marche
                        SET data_augmente = t.data_augmente,
                            est_retenu = TRUE
                        FROM tmp_updates t
                        WHERE marche.marche_id = t.marche_id
                        AND marche.est_retenu IS NOT TRUE
                        RETURNING marche.marche_id;
                    """)
                    updated = [r[0] for r in cur.fetchall()]
                    return updated
        finally:
            cur.close()

    def update_marche_augmente(self, marche_id, json_data):
        cursor = None
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

           # Suppression du doublon
            cursor.execute(f"""
                UPDATE {self.schema}.marche 
                SET data_augmente = %s,
                    est_retenu = TRUE
                WHERE marche_id = %s
            """, (json.dumps(json_data),marche_id,))

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"Erreur lors de l'ajout du marché en base: {e} ")
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

    # Gestion des concession

    def add_concession(self, source_id, file_id, file_date, index, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, json_data):
        """
        Ajoute une concession si celui-ci n'existe pas déjà
        ou remplace une concession si celle-ci est retrouvée dans la table concession avec une date de 
        publication maximale (modifications) antérieure à celle de la concession en entrée.
        Les données reçues sont comparées par leur hash (md5 de data_in) :
        - une concession strictement identique à celle déjà en base n'est ni réinsérée ni mise en doublon ;
        - une version déjà présente dans concession_doublon n'y est pas ajoutée une seconde fois.
        :return: concession_id l'id de l'enregistrement ajouté ou déjà en base, 0 si la concession est écartée comme doublon
        """
        concession_id = None
        cursor = None
        data_in = json.dumps(json_data)
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

            # Hash de la concession reçue (même expression que la colonne générée concession_doublon.data_in_hash)
            # et concession déjà en base pour la même clé, avec le hash de ses données
            cursor.execute(f"""
                SELECT h.data_in_hash, c.concession_id, c.max_date, LENGTH(c.concessionnaires), md5(c.data_in::text)
                FROM (SELECT md5(%s::jsonb::text) AS data_in_hash) h
                LEFT JOIN {self.schema}.concession c
                  ON c.id = %s AND c.autorite_concedante = %s AND c.concessionnaire = %s AND c.date_debut_execution = %s AND c.valeur_globale = %s
            """, (data_in, id, autorite_concedante, concessionnaire, date_debut_execution, valeur_globale,))
            data_in_hash, found_concession_id, found_max_date, found_len_concessionnaires, found_data_in_hash = cursor.fetchone()

            if found_concession_id is not None:
                if found_data_in_hash == data_in_hash:
                    # Concession strictement identique à celle déjà retenue (donnée renvoyée à l'identique par la source) :
                    # rien à écrire, l'id existant est renvoyé pour les mises à jour data_out / data_augmente
                    concession_id = found_concession_id

                elif found_max_date is not None and (file_date<found_max_date or found_len_concessionnaires<len(concessionnaire)):
                    # Insérer le nouvel enregistrement directement dans les doublons, sauf si cette version y est déjà
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.concession_doublon (concession_doublon_id, source_id, file_id, indx, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, date_creation, data_in)
                        VALUES (nextval('{self.schema}.s_concession_doublon'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (data_in_hash) DO NOTHING;
                    """, (source_id, file_id, index, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, file_date, data_in))
                    concession_id = 0

                else:
                    # Déplacer l'enregistrement en doublon existant, sauf si cette version y est déjà
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.concession_doublon (concession_doublon_id, concession_id, source_id, file_id, indx, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, date_creation, data_in, data_out, est_retenu)
                        SELECT nextval('{self.schema}.s_concession_doublon'), c.concession_id, c.source_id, c.file_id, c.indx, c.id, c.autorite_concedante, c.concessionnaire, c.concessionnaires, c.date_debut_execution, c.valeur_globale, c.objet, c.max_date, c.date_creation, c.data_in, c.data_out, c.est_retenu
                        FROM {self.schema}.concession c
                        WHERE (c.id = %s AND c.autorite_concedante = %s AND c.concessionnaire = %s AND c.date_debut_execution = %s AND c.valeur_globale = %s)
                        ON CONFLICT (data_in_hash) DO NOTHING
                    """, (id, autorite_concedante, concessionnaire, date_debut_execution, valeur_globale,))
            
                    # Suppression du doublon
                    cursor.execute(f"""
                        DELETE FROM {self.schema}.concession m
                        WHERE m.id = %s AND m.autorite_concedante = %s AND m.concessionnaire = %s AND m.date_debut_execution = %s AND m.valeur_globale = %s
                    """, (id, autorite_concedante, concessionnaire, date_debut_execution, valeur_globale,))
                    
                    # Insérer le nouvel enregistrement
                    cursor.execute(f"""
                        INSERT INTO {self.schema}.concession (concession_id, source_id, file_id, indx, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, date_creation, data_in)
                        VALUES (nextval('{self.schema}.s_concession'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id,  autorite_concedante, concessionnaire, date_debut_execution, valeur_globale) 
                        DO NOTHING
                        RETURNING concession_id;
                    """, (source_id, file_id, index, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, file_date, data_in))
                    row = cursor.fetchone()
                    if row is None:
                        # L'ancien enregistrement vient d'être supprimé : un conflit ici est anormal,
                        # on annule tout pour ne pas le perdre (il n'existerait plus que dans concession_doublon)
                        raise RuntimeError(f"conflit inattendu lors du remplacement de la concession {id}")
                    concession_id = row[0]

            else:
                # Insérer le nouvel enregistrement
                cursor.execute(f"""
                    INSERT INTO {self.schema}.concession (concession_id, source_id, file_id, indx, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, date_creation, data_in)
                    VALUES (nextval('{self.schema}.s_concession'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id,  autorite_concedante, concessionnaire, date_debut_execution, valeur_globale) 
                    DO NOTHING
                    RETURNING concession_id;
                """, (source_id, file_id, index, id, autorite_concedante, concessionnaire, concessionnaires, date_debut_execution, valeur_globale, objet, max_date, file_date, data_in))
                row = cursor.fetchone()
                if row is None:
                    # ON CONFLICT DO NOTHING : la concession existe déjà, elle est traitée comme un doublon
                    logging.warning(f"Concession {id} (autorité {autorite_concedante}) déjà présente en base : non insérée, considérée comme doublon")
                    concession_id = 0
                else:
                    concession_id = row[0]

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"{self.ERROR_MESSAGE_CONCESSION} (id {id}, autorité {autorite_concedante}) : {e}")
            concession_id = None
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

        return concession_id

    def update_concession(self, concession_id, json_data):
        cursor = None
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

           # Suppression du doublon
            cursor.execute(f"""
                UPDATE {self.schema}.concession
                SET data_out = %s
                WHERE concession_id = %s
            """, (json.dumps(json_data),concession_id,))

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"Erreur lors de la mise à jour de la concession {concession_id} en base: {e} ")
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()

    def bulk_update_concession_augmente(self, pairs, chunk_size=10000):
        """
        pairs: list of (concessionid (int), data_augmente (dict))
        chunk_size: number of rows to insert per execute_values call
        """
        try:
            with self.connection:
                with self.connection.cursor() as cur:
                    # create temp table that will be dropped at commit
                    cur.execute("""
                        CREATE TEMP TABLE tmp_updates(
                            concession_id bigint PRIMARY KEY,
                            data_augmente jsonb
                        ) ON COMMIT DROP;
                    """)

                    insert_sql = "INSERT INTO tmp_updates (concession_id, data_augmente) VALUES %s"
                    # insert in chunks
                    for i in range(0, len(pairs), chunk_size):
                        chunk = pairs[i:i + chunk_size]
                        values = [(mid, Json(j)) for mid, j in chunk]
                        execute_values(cur, insert_sql, values, page_size=1000)

                    # single UPDATE joining the temp table, only where not already retained
                    cur.execute(f"""
                        UPDATE {self.schema}.concession
                        SET data_augmente = t.data_augmente,
                            est_retenu = TRUE
                        FROM tmp_updates t
                        WHERE concession.concession_id = t.concession_id
                        RETURNING concession.concession_id;
                    """)
                    updated = [r[0] for r in cur.fetchall()]
                    return updated
        finally:
            cur.close()

    def update_concession_augmente(self, concession_id, json_data):
        cursor = None
        try:
            cursor = self.connection.cursor()

            # Démarrer une transaction
            cursor.execute("BEGIN;")

           # Suppression du doublon
            cursor.execute(f"""
                UPDATE {self.schema}.concession 
                SET data_augmente = %s,
                    est_retenu = TRUE
                WHERE concession_id = %s
                AND NOT est_retenu IS TRUE
            """, (json.dumps(json_data),concession_id,))

            # Valider la transaction
            self.connection.commit()

        except Exception as e:
            logging.error(f"Erreur lors de l'ajout de la concession en base: {e} ")
            # Annuler la transaction en cas d'erreur
            self.connection.rollback()

        finally:
            # Fermeture systématique du curseur après utilisation
            if cursor is not None:
                cursor.close()


    def find_or_add_step(self, step_name):
        """
        Recherche un step par son nom et l'ajoute s'il n'existe pas.
        :param step_name: Nom de l'étape à rechercher
        :return: step_id de l'étape
        """
        step_id = None
        cursor = None
        try:
            # Connexion à la base de données
            cursor = self.connection.cursor()

            # Vérification si l'étape existe déjà
            cursor.execute(f"SELECT step_id FROM {self.schema}.step WHERE name = %s", (step_name,))
            result = cursor.fetchone()

            if result:
                step_id = result[0]  # Récupère le step_id si trouvé
            else:
                # Si l'étape n'existe pas, l'ajouter
                cursor.execute(f"INSERT INTO {self.schema}.step (step_id, name, creation_date) VALUES (nextval('{self.schema}.s_step'), %s, NOW()) RETURNING step_id", (step_name,))
                step_id = cursor.fetchone()[0]  # Récupère le nouveau step_id

            # Commit des changements
            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_STEP, e)
        finally:
            # Fermeture de la connexion
            if cursor is not None:
                cursor.close()
            #if connection:
            #    connection.close()

        return step_id


    def find_or_add_exclusion_type(self, code):
        """ Recherche un type d'exclusion par son code ou nom et l'ajoute s'il n'existe pas. """
        exclusion_type_id = None
        cursor = None
        try:
            cursor = self.connection.cursor()
            
            cursor.execute(f"SELECT exclusion_type_id FROM {self.schema}.exclusion_type WHERE code = %s", (code, ))
            result = cursor.fetchone()

            if result:
                exclusion_type_id = result[0]  # Récupère l'id si trouvé
            else:
                cursor.execute(f"INSERT INTO {self.schema}.exclusion_type (exclusion_type_id, code, name, creation_date) VALUES (nextval('{self.schema}.s_exclusion_type'), %s, %s, NOW()) RETURNING exclusion_type_id", (code, code))
                exclusion_type_id = cursor.fetchone()[0]  # Récupère le nouvel id

            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_EXCLUSION, e)
        finally:
            if cursor is not None:
                cursor.close()
            #if connection:
            #    connection.close()

        return exclusion_type_id


    def add_error(self, session_id:int, step_id:int, source_id:int, file_id:int, exclusion_type_id:int, message, error, path, position:int, id_content:str, content):
        """
        Ajoute un enregistrement dans la table error du schéma courant
        :param session_id: INT8, identifiant de la session
        :param step_id: INT8, identifiant de l'étape
        :param source_id: INT8, identifiant de la source
        :param file_id: INT8, identifiant du fichier
        :param exclusion_type_id: INT8, identifiant du type d'exclusion
        :param message: VARCHAR(256), message
        :param error: VARCHAR(256), message d'erreur
        :param path: VARCHAR(256), Chemin de l'erreur
        :param position: VARCHAR(256), position
        :param id_content: VARCHAR(128), Identifiant de l'enregistrement exclu/invalide (extrait du contenu en erreur "content")
        :param content: BYTEA, contenu
        """
        cursor = None
        try:
            # Connexion à la base de données
            #connection_params = self.connection_params
            #connection = psycopg2.connect(**connection_params)
            cursor = self.connection.cursor()

            # Instruction SQL pour insérer un enregistrement
            insert_query = f"""
                INSERT INTO {self.schema}.error (error_id, session_id, step_id, source_id, file_id, exclusion_type_id, message, error, path, position, id_content, content, creation_date)
                VALUES (nextval('{self.schema}.s_error'), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            """

            # Exécution de la requête d'insertion
            if len(str(content))>4096:
                content = str(content)[0:4090]+"..." 
            if len(str(error))>2048:
                error = str(error)[0:1020]+" (...) "+str(error)[len(str(error))-1020:len(str(error))] 
            cursor.execute(insert_query, (session_id, step_id, source_id, file_id, exclusion_type_id, message, error, path, position, id_content, str(content)))

            # Commit des changements
            self.connection.commit()

        except Exception as e:
            logging.error("%s %s", self.ERROR_MESSAGE_SESSION_ERROR, e)
        finally:
            # Fermeture de la connexion
            if cursor is not None:
                cursor.close()
            #if connection:
            #    connection.close()

    # Methodes utiles

    def extract_json_to_file_for_month(self,file_path:str,ref_date: str):
        """
        Génère le fichier decp-global.json à partir des enregistrements 
        des tables marché et concession ayant un data_out non null (données valides et nettoyées dans decp-rama)
        """
        sub_query = ""
        if ref_date is not None:
            file_path = file_path.replace('.','-'+ref_date+'.')
            sub_query = f"AND substring(max_date,1,7)='{ref_date}'"
        keep_db_id = ref_date is not None
        logging.info (f"Launching generation for {file_path}")
        try:
            utilsJson = UtilsJson()

            # Write incrementally to avoid loading hundreds of thousands of rows in RAM
            with open(file_path, 'w') as outfile:
                outfile.write('{\n  "marches": {\n    "marche": [')

                # Stream marches
                with self.connection.cursor(name="marche_cursor") as marche_cur:
                    marche_cur.itersize = 10000  # fetch in chunks from server
                    query = f"SELECT data_out FROM {self.schema}.marche WHERE data_out is not null {sub_query}"
                    marche_cur.execute(query)

                    first = True
                    for row in marche_cur:
                        outfile.write('\n' if first else ',\n')
                        outfile.write(json.dumps(utilsJson.format_json(row[0], keep_db_id)))
                        first = False

                if ref_date is None:
                    outfile.write('\n    ],\n "contrat-concession": [')
                    first = True
                    
                # Stream concessions (same parent node as marches)
                with self.connection.cursor(name="concession_cursor") as concession_cur:
                    concession_cur.itersize = 10000
                    query = f"SELECT data_out FROM {self.schema}.concession WHERE data_out is not null {sub_query}"
                    concession_cur.execute(query)

                    for row in concession_cur:
                        outfile.write('\n' if first else ',\n')
                        outfile.write(json.dumps(utilsJson.format_json(row[0], keep_db_id)))
                        first = False

                outfile.write('\n    ]\n  }\n}')

        except Exception as e:
            logging.error(f"Erreur lors de l'exttaction : {e} ")
        logging.info (f"{file_path} created")
        
    def extract_json_to_file(self,file_path:str,generate_month=True):
        if generate_month:
            start_year, start_month = 2024, 1
            today = date.today()  
            end_year, end_month = today.year, today.month

            # Sauvegarde des marchés et concessions uniques regroupées par année et mois de date de 
            year, month = start_year, start_month
            while (year, month) <= (end_year, end_month):
                ref_date = f"{year}-{month:02d}"
                self.extract_json_to_file_for_month(file_path,ref_date)
                if month == 12:
                    year += 1
                    month = 1
                else:
                    month += 1

        self.extract_json_to_file_for_month(file_path,None)

    def close(self):
        self.connection.close()
