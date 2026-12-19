import os
from dotenv import load_dotenv

load_dotenv()

# --- Correction Render : postgres:// n'est plus accepté ---
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///bensa_v2.db")
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

SECRET_KEY = os.environ.get("SECRET_KEY", "changez-cette-cle-en-production")
SQLALCHEMY_DATABASE_URI = DATABASE_URL
SQLALCHEMY_TRACK_MODIFICATIONS = False
SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 300}

# Cloudinary (CV, photos, registres de commerce, vidéos de formation)
CLOUDINARY_URL = os.environ.get("CLOUDINARY_URL", "")

# Compte administrateur (seedé au démarrage)
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@bensa.africa")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "BensaAdmin2026!")

# Tailles maximales
MAX_VIDEO_BYTES = 8 * 1024 * 1024   # 8 Mo pour une vidéo de formation
MAX_DOC_BYTES = 5 * 1024 * 1024     # 5 Mo pour CV, lettre, registre

# Sélecteur de pays (inscription et recherche uniquement, pas sur la page d'accueil)
PAYS = ["Bénin", "Côte d'Ivoire", "Togo"]

NIVEAUX = ["DEAT", "Licence 1", "Licence 2", "Licence 3", "Master 1", "Master 2"]

# Durées de vie des contenus (en mois)
DUREE_OFFRE_MOIS = 3        # offres, vidéos, bourses, formations
DUREE_CV_MOIS = 9           # CV des étudiants
DELAI_REGISTRE_MOIS = 4     # délai pour envoyer le registre de commerce (entreprise sans registre)
