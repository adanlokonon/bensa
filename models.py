BENSA v2.1 — models.py (vérifié, conforme à app.py)

BENSA v2.1 — models.py
Document généré le 04/12/2026 à partir du fichier que tu as envoyé, après vérification champ par champ et relation par
relation avec app.py.
Aucune erreur trouvée dans models.py lui-même : toutes les classes, colonnes et relations (User,
Etudiant, Entreprise, Offre, VideoFormation, Candidature, Message, JournalAdmin) correspondent
exactement à ce que app.py utilise (y compris la propriété docs_liste et les backrefs offre/candidatures).
Le seul problème trouvé était côté app.py (migration incomplète, voir le PDF app.py) — ce fichier
models.py est donc livré inchangé.
 1 from datetime import datetime, timezone
 2 from flask_sqlalchemy import SQLAlchemy
 3 
 4 db = SQLAlchemy()
 5 
 6 
 7 def now():
 8 return datetime.now(timezone.utc)
 9 
 10 
 11 class User(db.Model):
 12 __tablename__ = "users"
 13 id = db.Column(db.Integer, primary_key=True)
 14 email = db.Column(db.String(255), unique=True, nullable=False, index=True)
 15 password_hash = db.Column(db.String(255), nullable=False)
 16 role = db.Column(db.String(20), nullable=False, default="etudiant") # etudiant / entreprise / admin
 17 actif = db.Column(db.Boolean, default=True)
 18 pays = db.Column(db.String(60))
 19 created_at = db.Column(db.DateTime, default=now)
 20 
 21 etudiant = db.relationship("Etudiant", backref="user", uselist=False, cascade="all,delete")
 22 entreprise = db.relationship("Entreprise", backref="user", uselist=False, cascade="all,delete")
 23 messages = db.relationship("Message", backref="user", cascade="all,delete")
 24 
 25 
 26 class Etudiant(db.Model):
 27 __tablename__ = "etudiants"
 28 id = db.Column(db.Integer, primary_key=True)
 29 user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
 30 prenom = db.Column(db.String(80), nullable=False)
 31 nom = db.Column(db.String(80), nullable=False)
 32 telephone = db.Column(db.String(30))
 33 ecole = db.Column(db.String(160))
 34 filiere = db.Column(db.String(160))
 35 niveau_etudes = db.Column(db.String(30), nullable=False) # DEAT, L1, L2, L3, Master 1, Master 2
 36 photo_url = db.Column(db.String(400))
 37 cv_url = db.Column(db.String(400))
 38 date_depot_cv = db.Column(db.Date) # date du dernier dépôt de CV
 39 date_expiration_cv = db.Column(db.Date) # date_depot_cv + 9 mois
 40 ville = db.Column(db.String(120))
 41 
 42 
 43 class Entreprise(db.Model):
 44 __tablename__ = "entreprises"
 45 id = db.Column(db.Integer, primary_key=True)
 46 # user_id nullable : NULL = fiche vitrine de la page d'accueil (sans compte)
 47 user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
 48 nom = db.Column(db.String(180), nullable=False)
 49 responsable = db.Column(db.String(160)) # nom du responsable (sans registre)
 50 secteur = db.Column(db.String(160))
 51 rcm_numero = db.Column(db.String(80)) # n° registre de commerce (si disponible)
 52 registre_url = db.Column(db.String(400)) # 1ère page du registre (Cloudinary)
 53 # en_attente / valide / rejete / suspendu /
 54 # en_attente_sans_registre / valide_sans_registre / suspendu_registre
 55 statut = db.Column(db.String(30), default="en_attente")
 56 pays = db.Column(db.String(60))
 57 ville = db.Column(db.String(120))
 58 adresse = db.Column(db.String(300))
 59 latitude = db.Column(db.Float)
 60 longitude = db.Column(db.Float)
 61 description = db.Column(db.Text)
 62 site_web = db.Column(db.String(250))
 63 telephone = db.Column(db.String(30))
 64 est_reference = db.Column(db.Boolean, default=False) # entreprises vitrine de la page d'accueil
 65 date_inscription = db.Column(db.Date) # jour d'inscription
 66 date_limite_registre = db.Column(db.Date) # date_inscription + 4 mois (sans registre)
 67 dernier_rappel = db.Column(db.String(5)) # dernier rappel envoyé : 30 / 7 / 1
 68 
 69 
 70 class Offre(db.Model):
 71 __tablename__ = "offres"
 72 id = db.Column(db.Integer, primary_key=True)
 73 entreprise_id = db.Column(db.Integer, db.ForeignKey("entreprises.id")) # NULL = publication admin
 74 publiee_par_admin = db.Column(db.Boolean, default=False)
 75 titre = db.Column(db.String(200), nullable=False)
 76 type_offre = db.Column(db.String(30), nullable=False) # emploi / stage / formation / bourse
 77 description = db.Column(db.Text, nullable=False)
 78 pays = db.Column(db.String(60))
 79 ville = db.Column(db.String(120))
 80 documents_requis = db.Column(db.String(120), default="cv") # ex: "cv,lettre_motivation"
 81 date_limite = db.Column(db.Date)
 82 date_publication = db.Column(db.Date)
 83 date_expiration = db.Column(db.Date) # date_publication + 3 mois
 84 active = db.Column(db.Boolean, default=True)
 85 created_at = db.Column(db.DateTime, default=now)
 86 
 87 entreprise = db.relationship("Entreprise", backref="offres")
 88 candidatures = db.relationship("Candidature", backref="offre", cascade="all,delete")
 89 
 90 @property
 91 def docs_liste(self):
 92 return [d.strip() for d in (self.documents_requis or "cv").split(",") if d.strip()]
 93 
 94 
 95 class VideoFormation(db.Model):
 96 __tablename__ = "video_formations"
 97 id = db.Column(db.Integer, primary_key=True)
 98 titre = db.Column(db.String(200), nullable=False)
 99 description = db.Column(db.Text)
 100 video_url = db.Column(db.String(500)) # Cloudinary (jamais de binaire en base)
 101 mimetype = db.Column(db.String(80))
 102 taille = db.Column(db.Integer)
 103 date_publication = db.Column(db.Date)
 104 date_expiration = db.Column(db.Date) # date_publication + 3 mois
 105 active = db.Column(db.Boolean, default=True)
 106 created_at = db.Column(db.DateTime, default=now)
 107 
 108 
 109 class Candidature(db.Model):
 110 __tablename__ = "candidatures"
 111 id = db.Column(db.Integer, primary_key=True)
 112 offre_id = db.Column(db.Integer, db.ForeignKey("offres.id"), nullable=False)
 113 etudiant_id = db.Column(db.Integer, db.ForeignKey("etudiants.id"), nullable=False)
 114 cv_url = db.Column(db.String(400))
 115 lettre_url = db.Column(db.String(400))
 116 message = db.Column(db.Text)
 117 statut = db.Column(db.String(30), default="envoyee") # envoyee / vue / acceptee / rejetee
 118 created_at = db.Column(db.DateTime, default=now)
 119 
 120 etudiant = db.relationship("Etudiant", backref="candidatures")
 121 
 122 
 123 class Message(db.Model):
 124 """Messages internes : rappels registre de commerce, CV expiré, etc."""
 125 __tablename__ = "messages"
 126 id = db.Column(db.Integer, primary_key=True)
 127 user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
 128 contenu = db.Column(db.Text, nullable=False)
 129 created_at = db.Column(db.DateTime, default=now)
 130 
 131 
 132 class JournalAdmin(db.Model):
 133 """Traçabilité des actions d'administration."""
 134 __tablename__ = "journal_admin"
 135 id = db.Column(db.Integer, primary_key=True)
 136 action = db.Column(db.String(200), nullable=False)
 137 created_at = db.Column(db.DateTime, default=now)
 138
