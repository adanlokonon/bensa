from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def now():
    return datetime.now(timezone.utc)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="etudiant")  # etudiant / entreprise / admin
    actif = db.Column(db.Boolean, default=True)
    pays = db.Column(db.String(60))
    created_at = db.Column(db.DateTime, default=now)

    etudiant = db.relationship("Etudiant", backref="user", uselist=False, cascade="all,delete")
    entreprise = db.relationship("Entreprise", backref="user", uselist=False, cascade="all,delete")
    messages = db.relationship("Message", backref="user", cascade="all,delete")


class Etudiant(db.Model):
    __tablename__ = "etudiants"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    prenom = db.Column(db.String(80), nullable=False)
    nom = db.Column(db.String(80), nullable=False)
    telephone = db.Column(db.String(30))
    ecole = db.Column(db.String(160))
    filiere = db.Column(db.String(160))
    niveau_etudes = db.Column(db.String(30), nullable=False)  # DEAT, L1, L2, L3, Master 1, Master 2
    photo_url = db.Column(db.String(400))
    cv_url = db.Column(db.String(400))
    date_depot_cv = db.Column(db.Date)            # date du dernier dépôt de CV
    date_expiration_cv = db.Column(db.Date)       # date_depot_cv + 9 mois
    ville = db.Column(db.String(120))


class Entreprise(db.Model):
    __tablename__ = "entreprises"
    id = db.Column(db.Integer, primary_key=True)
    # user_id nullable : NULL = fiche vitrine de la page d'accueil (sans compte)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    nom = db.Column(db.String(180), nullable=False)
    responsable = db.Column(db.String(160))               # nom du responsable (sans registre)
    secteur = db.Column(db.String(160))
    rcm_numero = db.Column(db.String(80))                 # n° registre de commerce (si disponible)
    registre_url = db.Column(db.String(400))              # 1ère page du registre (Cloudinary)
    # en_attente / valide / rejete / suspendu /
    # en_attente_sans_registre / valide_sans_registre / suspendu_registre
    statut = db.Column(db.String(30), default="en_attente")
    pays = db.Column(db.String(60))
    ville = db.Column(db.String(120))
    adresse = db.Column(db.String(300))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    description = db.Column(db.Text)
    site_web = db.Column(db.String(250))
    telephone = db.Column(db.String(30))
    est_reference = db.Column(db.Boolean, default=False)  # entreprises vitrine de la page d'accueil
    date_inscription = db.Column(db.Date)                 # jour d'inscription
    date_limite_registre = db.Column(db.Date)             # date_inscription + 4 mois (sans registre)
    dernier_rappel = db.Column(db.String(5))              # dernier rappel envoyé : 30 / 7 / 1


class Offre(db.Model):
    __tablename__ = "offres"
    id = db.Column(db.Integer, primary_key=True)
    entreprise_id = db.Column(db.Integer, db.ForeignKey("entreprises.id"))  # NULL = publication admin
    publiee_par_admin = db.Column(db.Boolean, default=False)
    titre = db.Column(db.String(200), nullable=False)
    type_offre = db.Column(db.String(30), nullable=False)  # emploi / stage / formation / bourse
    description = db.Column(db.Text, nullable=False)
    pays = db.Column(db.String(60))
    ville = db.Column(db.String(120))
    documents_requis = db.Column(db.String(120), default="cv")  # ex: "cv,lettre_motivation"
    date_limite = db.Column(db.Date)
    date_publication = db.Column(db.Date)
    date_expiration = db.Column(db.Date)                  # date_publication + 3 mois
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=now)

    entreprise = db.relationship("Entreprise", backref="offres")
    candidatures = db.relationship("Candidature", backref="offre", cascade="all,delete")

    @property
    def docs_liste(self):
        return [d.strip() for d in (self.documents_requis or "cv").split(",") if d.strip()]


class VideoFormation(db.Model):
    __tablename__ = "video_formations"
    id = db.Column(db.Integer, primary_key=True)
    titre = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    video_url = db.Column(db.String(500))   # Cloudinary (jamais de binaire en base)
    mimetype = db.Column(db.String(80))
    taille = db.Column(db.Integer)
    date_publication = db.Column(db.Date)
    date_expiration = db.Column(db.Date)    # date_publication + 3 mois
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=now)


class Candidature(db.Model):
    __tablename__ = "candidatures"
    id = db.Column(db.Integer, primary_key=True)
    offre_id = db.Column(db.Integer, db.ForeignKey("offres.id"), nullable=False)
    etudiant_id = db.Column(db.Integer, db.ForeignKey("etudiants.id"), nullable=False)
    cv_url = db.Column(db.String(400))
    lettre_url = db.Column(db.String(400))
    message = db.Column(db.Text)
    statut = db.Column(db.String(30), default="envoyee")  # envoyee / vue / acceptee / rejetee
    created_at = db.Column(db.DateTime, default=now)

    etudiant = db.relationship("Etudiant", backref="candidatures")


class Message(db.Model):
    """Messages internes : rappels registre de commerce, CV expiré, etc."""
    __tablename__ = "messages"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    contenu = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class JournalAdmin(db.Model):
    """Traçabilité des actions d'administration."""
    __tablename__ = "journal_admin"
    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, default=now)
