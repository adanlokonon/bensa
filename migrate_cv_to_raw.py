"""
migrate_cv_to_raw.py
---------------------
Script à exécuter UNE SEULE FOIS pour corriger les CV et preuves de paiement
déjà uploadés sur Cloudinary avec resource_type="image" (bloqués par la
restriction de sécurité PDF), en les re-uploadant avec resource_type="raw".

IMPORTANT — à faire AVANT de lancer ce script :
  1. Corriger app.py : remplacer resource_type="auto" par resource_type="raw"
     dans depot_cv() et abonnement_entreprise().
  2. Déployer cette correction (les nouveaux CV doivent déjà arriver en "raw").
  3. Lancer ce script une seule fois pour rattraper les anciens fichiers cassés.

Prérequis : pip install requests (si pas déjà installé)
Placer ce fichier à la racine du projet (à côté de app.py et models.py).

Usage :
    python migrate_cv_to_raw.py
"""
import os
import time
import requests
import cloudinary
import cloudinary.uploader
from dotenv import load_dotenv

from models import get_connection

load_dotenv()

CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME")
API_KEY = os.getenv("CLOUDINARY_API_KEY")
API_SECRET = os.getenv("CLOUDINARY_API_SECRET")

cloudinary.config(
    cloud_name=CLOUD_NAME,
    api_key=API_KEY,
    api_secret=API_SECRET,
    secure=True,
)


def telecharger_original(url_existante):
    """
    Télécharge le fichier depuis son URL Cloudinary actuelle (celle en
    /image/upload/...), en s'authentifiant avec les clés API (HTTP Basic Auth).
    Cette authentification permet de contourner la restriction de livraison
    publique des PDF, sans passer par l'API "private download" (qui ne
    s'applique qu'aux fichiers uploadés avec type="private", pas notre cas).
    """
    resp = requests.get(url_existante, auth=(API_KEY, API_SECRET), timeout=30)
    resp.raise_for_status()
    return resp.content


def migrer_table(conn, table, colonne_url, colonne_public_id, dossier_cloudinary, id_colonne="id"):
    lignes = conn.execute(
        f"SELECT {id_colonne}, {colonne_url}, {colonne_public_id} "
        f"FROM {table} WHERE {colonne_url} IS NOT NULL"
    ).fetchall()

    print(f"\n--- {table} : {len(lignes)} fichier(s) à vérifier ---")

    for ligne in lignes:
        row_id = ligne[id_colonne]
        url_actuelle = ligne[colonne_url] or ""
        public_id_actuel = ligne[colonne_public_id]

        if not url_actuelle or not public_id_actuel:
            print(f"[{table}#{row_id}] Pas d'URL/public_id enregistré, ignoré.")
            continue

        if "/raw/upload/" in url_actuelle:
            print(f"[{table}#{row_id}] Déjà en 'raw', ignoré.")
            continue

        try:
            print(f"[{table}#{row_id}] Téléchargement de l'original ({public_id_actuel})...")
            contenu = telecharger_original(url_actuelle)

            print(f"[{table}#{row_id}] Ré-upload en resource_type='raw'...")
            resultat = cloudinary.uploader.upload(
                contenu,
                folder=dossier_cloudinary,
                resource_type="raw",
            )
            nouvelle_url = resultat.get("secure_url")
            nouveau_public_id = resultat.get("public_id")

            conn.execute(
                f"UPDATE {table} SET {colonne_url}=%s, {colonne_public_id}=%s WHERE {id_colonne}=%s",
                (nouvelle_url, nouveau_public_id, row_id)
            )
            conn.commit()
            print(f"[{table}#{row_id}] OK -> {nouvelle_url}")

            # Supprime l'ancien fichier "image" pour ne pas garder de doublons inutiles
            try:
                cloudinary.uploader.destroy(public_id_actuel, resource_type="image")
            except Exception as e:
                print(f"[{table}#{row_id}] Avertissement : suppression de l'ancien fichier échouée ({e})")

        except Exception as e:
            print(f"[{table}#{row_id}] ÉCHEC : {e}")

        time.sleep(0.3)  # petite pause pour ne pas saturer l'API Cloudinary


def main():
    conn = get_connection()
    try:
        migrer_table(conn, "etudiant", "cv_url", "cv_public_id", "bensa/cv")
        migrer_table(conn, "paiement", "preuve_url", "preuve_public_id", "bensa/preuves", id_colonne="id")
    finally:
        conn.close()

    print("\nMigration terminée.")


if __name__ == "__main__":
    main()
