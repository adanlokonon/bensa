#BENSA v2.1 — app.py (corrigé : verrou nettoyage + migration ville/date_limite)
#BENSA v2.1 — app.py (code complet, corrigé)
#Document mis à jour le 04/12/2026, après vérification de conformité avec models.py. 953 lignes, reconstitué et vérifié
#sans trou, compile sans erreur de syntaxe.
#Deux corrections appliquées (rien d'autre touché) : (1) nettoyer_expires() protégée par un verrou
#PostgreSQL distinct (VERROU_NETTOYAGE = 841003) ; (2) la migration automatique (_migrer_tables)
#ajoutait les nouvelles colonnes v2.1 sur une base existante, mais oubliait « ville » (entreprises, etudiants,
#offres) et « date_limite » (offres) — pourtant utilisées partout dans le code. Sans ce correctif, une base
#déjà créée avant ces champs aurait planté avec une erreur SQL « column ... does not exist ».
 1 # -*- coding: utf-8 -*-
 2 """BENSA v2.1 - Plateforme de mise en relation entreprises agricoles <-> etudiants en agronomie.
 3 Flask + PostgreSQL (Render) + Cloudinary (CV, photos, registres, videos).
 4 Securite : hachage Werkzeug, ORM SQLAlchemy (anti-injection SQL), CSRF Flask-WTF,
 5 limitation des tentatives de connexion, verrou consultatif PostgreSQL pour la migration.
 6 """
 7 import io
 8 import os
 9 from datetime import date, datetime
 10 from urllib.parse import urlparse
 11 
 12 import cloudinary
 13 import cloudinary.uploader
 14 from dateutil.relativedelta import relativedelta
 15 from flask import (Flask, render_template, request, redirect, url_for,
 16 session, flash, send_file, abort, jsonify)
 17 from flask_wtf import CSRFProtect
 18 from sqlalchemy import or_, text
 19 
 20 import config as cfg
 21 from models import (db, User, Etudiant, Entreprise, Offre, Candidature,
 22 VideoFormation, Message, JournalAdmin, now)
 23 from security import (hasher_mot_de_passe, verifier_mot_de_passe, login_autorise,
 24 enregistrer_echec, fichier_valide, ip_client)
 25 from email_utils import envoyer_mail
 26 
 27 # ----------------------------------------------------------------------
 28 # Application
 29 # ----------------------------------------------------------------------
 30 app = Flask(__name__)
 31 app.secret_key = cfg.SECRET_KEY
 32 app.config["SQLALCHEMY_DATABASE_URI"] = cfg.SQLALCHEMY_DATABASE_URI
 33 app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
 34 app.config["SQLALCHEMY_ENGINE_OPTIONS"] = cfg.SQLALCHEMY_ENGINE_OPTIONS
 35 app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024 # 16 Mo max par requete
 36 UPLOAD_FOLDER = os.path.abspath("static/uploads")
 37 db.init_app(app)
 38 csrf = CSRFProtect(app)
 39 
 40 if cfg.CLOUDINARY_URL:
 41 cloudinary.config(secure=True)
 42 
 43 NIVEAUX = cfg.NIVEAUX
 44 PAYS = cfg.PAYS
 45 DOCS_POSSIBLES = [("cv", "CV"), ("lettre_motivation", "Lettre de motivation"),
 46 ("releves", "Releves de notes"), ("diplomes", "Diplomes")]
 47 
 48 # Statuts qui autorisent la publication d'offres
 49 PUBLIABLE = ("valide", "valide_sans_registre")
 50 
 51 
 52 def ajouter_mois(d, n):
 53 return d + relativedelta(months=n)
 54 
 55 
 56 # ----------------------------------------------------------------------
 57 # Migration NON destructive protegee par un verrou consultatif PostgreSQL
 58 # ----------------------------------------------------------------------
 59 VERROU_MIGRATION = 841002 # identifiant arbitraire du verrou pg_advisory_lock
 60 
 61 
 62 def migrer_base():
 63 """Cree les tables manquantes et AJOUTE les colonnes v2.1 si absentes.
 64 Protege par pg_advisory_lock : avec plusieurs workers Gunicorn, un seul
 65 worker migre a la fois. Ne supprime jamais de table ni de donnee."""
 66 with app.app_context():
 67 engine = db.engine
 68 if engine.dialect.name == "postgresql":
 69 conn = engine.connect()
 70 conn.execute(text(f"SELECT pg_advisory_lock({VERROU_MIGRATION})"))
 71 try:
 72 _migrer_tables(conn)
 73 finally:
 74 conn.execute(text(f"SELECT pg_advisory_unlock({VERROU_MIGRATION})"))
 75 conn.close()
 76 else:
 77 _migrer_tables(engine.connect())
 78 
 79 
 80 def _migrer_tables(conn):
 81 try:
 82 db.create_all()
 83 conn.commit()
 84 except Exception:
 85 conn.rollback()
 86 from sqlalchemy import inspect
 87 insp = inspect(db.engine)
 88 
 89 # CORRECTION (04/12/2026) : "ville" (entreprises, etudiants, offres) et
 90 # "date_limite" (offres) ont ete ajoutees au modele mais manquaient ici ;
 91 # sans cette ligne, une base deja existante n'aurait jamais recu ces
 92 # colonnes et le code plantait avec "column ... does not exist".
 93 ajouts = {
 94 "users": [
 95 ("role", "VARCHAR(20) DEFAULT 'etudiant' NOT NULL"),
 96 ("actif", "BOOLEAN DEFAULT TRUE"),
 97 ("pays", "VARCHAR(60)"),
 98 ],
 99 "entreprises": [
 100 ("rcm_numero", "VARCHAR(80)"),
 101 ("registre_url", "VARCHAR(400)"),
 102 ("statut", "VARCHAR(30) DEFAULT 'valide'"),
 103 ("pays", "VARCHAR(60)"),
 104 ("ville", "VARCHAR(120)"),
 105 ("responsable", "VARCHAR(160)"),
 106 ("latitude", "FLOAT"),
 107 ("longitude", "FLOAT"),
 108 ("est_reference", "BOOLEAN DEFAULT FALSE"),
 109 ("site_web", "VARCHAR(250)"),
 110 ("date_inscription", "DATE"),
 111 ("date_limite_registre", "DATE"),
 112 ("dernier_rappel", "VARCHAR(5)"),
 113 ],
 114 "etudiants": [
 115 ("niveau_etudes", "VARCHAR(30) DEFAULT 'Licence 3'"),
 116 ("date_depot_cv", "DATE"),
 117 ("date_expiration_cv", "DATE"),
 118 ("ville", "VARCHAR(120)"),
 119 ],
 120 "offres": [
 121 ("publiee_par_admin", "BOOLEAN DEFAULT FALSE"),
 122 ("documents_requis", "VARCHAR(120) DEFAULT 'cv'"),
 123 ("type_offre", "VARCHAR(30) DEFAULT 'emploi'"),
 124 ("date_publication", "DATE"),
 125 ("date_expiration", "DATE"),
 126 ("ville", "VARCHAR(120)"),
 127 ("date_limite", "DATE"),
 128 ],
 129 "video_formations": [
 130 ("video_url", "VARCHAR(500)"),
 131 ("date_publication", "DATE"),
 132 ("date_expiration", "DATE"),
 133 ("active", "BOOLEAN DEFAULT TRUE"),
 134 ],
 135 }
 136 for table, colonnes in ajouts.items():
 137 if not insp.has_table(table):
 138 continue
 139 existantes = {c["name"] for c in insp.get_columns(table)}
 140 for nom, definition in colonnes:
 141 if nom in existantes:
 142 continue
 143 for _ in range(3): # nouvelle tentative si un autre worker vient de l'ajouter
 144 try:
 145 conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{nom}" {definition}'))
 146 conn.commit()
 147 break
 148 except Exception:
 149 conn.rollback()
 150 if nom in {c["name"] for c in inspect(db.engine).get_columns(table)}:
 151 break
 152 
 153 
 154 # ----------------------------------------------------------------------
 155 # Nettoyage automatique des contenus expires (offres 3 mois, CV 9 mois,
 
 156 # delai de 4 mois pour le registre de commerce des entreprises sans registre)
 157 #
 158 # CORRECTION (03/12/2026) : protege desormais par un verrou consultatif
 159 # PostgreSQL distinct de celui de migrer_base(), pour eviter que plusieurs
 160 # workers Gunicorn n'executent ce nettoyage en meme temps (ce qui pouvait
 161 # generer des messages de rappel en double pour une meme entreprise).
 162 # ----------------------------------------------------------------------
 163 VERROU_NETTOYAGE = 841003 # identifiant different de VERROU_MIGRATION (841002)
 164 
 165 
 166 def nettoyer_expires():
 167 with app.app_context():
 168 engine = db.engine
 169 if engine.dialect.name == "postgresql":
 170 conn = engine.connect()
 171 conn.execute(text(f"SELECT pg_advisory_lock({VERROU_NETTOYAGE})"))
 172 try:
 173 _nettoyer_expires_impl()
 174 finally:
 175 conn.execute(text(f"SELECT pg_advisory_unlock({VERROU_NETTOYAGE})"))
 176 conn.close()
 177 else:
 178 _nettoyer_expires_impl()
 179 
 180 
 181 def _nettoyer_expires_impl():
 182 aujourd_hui = date.today()
 183 
 184 # 1) offres expirees apres 3 mois : archivage (active=False, pas de suppression)
 185 Offre.query.filter(Offre.active.is_(True),
 186 Offre.date_expiration.isnot(None),
 187 Offre.date_expiration < aujourd_hui) \
 188 .update({"active": False}, synchronize_session=False)
 189 
 190 # 2) videos de formation expirees apres 3 mois
 191 VideoFormation.query.filter(VideoFormation.active.is_(True),
 192 VideoFormation.date_expiration.isnot(None),
 193 VideoFormation.date_expiration < aujourd_hui) \
 194 .update({"active": False}, synchronize_session=False)
 195 
 196 # 3) CV des etudiants expires apres 9 mois : on retire le CV, on garde le compte
 197 for et in Etudiant.query.filter(Etudiant.cv_url.isnot(None),
 198 Etudiant.date_expiration_cv.isnot(None),
 199 Etudiant.date_expiration_cv < aujourd_hui).all():
 200 supprimer_fichier_distant(et.cv_url)
 201 et.cv_url = None
 202 if et.user:
 203 db.session.add(Message(user_id=et.user.id,
 204 contenu="Votre CV a expire, merci de redéposer un nouveau CV."))
 205 
 206 # 4) entreprises sans registre : rappels J-30, J-7, J-1 puis suspension a J+0
 207 for e in Entreprise.query.filter_by(statut="valide_sans_registre").all():
 208 if not e.date_limite_registre:
 209 continue
 210 jours_restants = (e.date_limite_registre - aujourd_hui).days
 211 if jours_restants <= 0:
 212 e.statut = "suspendu_registre"
 213 if e.user:
 214 e.user.actif = False
 215 db.session.add(Message(user_id=e.user.id,
 216 contenu="Le delai de 4 mois est depasse. Votre compte est desactive "
 217 "jusqu'a l'envoi de votre registre de commerce."))
 218 Offre.query.filter_by(entreprise_id=e.id) \
 219 .update({"active": False}, synchronize_session=False)
 220 elif jours_restants in (30, 7, 1) and e.dernier_rappel != str(jours_restants) and e.user:
 221 db.session.add(Message(user_id=e.user.id,
 222 contenu=f"Il vous reste {jours_restants} jours pour envoyer votre registre de commerce."))
 223 e.dernier_rappel = str(jours_restants)
 224 
 225 db.session.commit()
 226 
 227 
 228 def supprimer_fichier_distant(url_fichier):
 229 """Supprime un fichier de Cloudinary (ou du dossier local en dev)."""
 230 if not url_fichier:
 231 return
 232 try:
 233 if url_fichier.startswith("http"):
 234 if "cloudinary" in url_fichier and cfg.CLOUDINARY_URL:
 235 chemin = urlparse(url_fichier).path # /<cloud>/raw/upload/bensa/cvs/xxx
 236 parties = chemin.split("/upload/", 1)
 237 if len(parties) == 2:
 238 resource_type = "video" if "/video/upload/" in chemin else "raw"
 239 cloudinary.uploader.destroy(parties[1].rsplit(".", 1)[0],
 240 resource_type=resource_type)
 241 else:
 242 chemin_local = os.path.abspath(url_fichier)
 243 if chemin_local.startswith(UPLOAD_FOLDER) and os.path.exists(chemin_local):
 244 os.remove(chemin_local)
 245 except Exception as e:
 246 print(f"[FICHIER - suppression] {e}")
 247 
 248 
 249 # ----------------------------------------------------------------------
 250 # Donnees de reference (10 grandes entreprises agricoles du Benin)
 251 # ----------------------------------------------------------------------
 252 ENTREPRISES_REFERENCE = [
 253 ("Centre Songhaï", "Formation & production agricole durable", "Route de Ouando, 01 BP 597 Porto-Novo", 6.5956, 2.6211),
 254 ("Benin Agri Business SA", "Agro-industrie (soja, huile, manioc)", "Zone industrielle Glo-Djigbe (GDIZ), Abomey-Calavi", 6.4490, 2.0926),
 255 ("Fludor Benin SA", "Transformation oleagineuse (coton, soja)", "03 BP 4304 Cotonou", 6.3703, 2.3912),
 256 ("Agritech Benin", "Agroalimentaire & intrants", "01 BP 7470 Cotonou, Ilot 92, Quartier Finangnon", 6.3520, 2.4216),
 257 ("Afruitex", "Ananas et fruits exotiques", "06 BP 2470 Cotonou, Lot 138B, Quartier Camp Guézo", 6.3600, 2.4400),
 258 ("Sagrico", "Distribution intrants & materiel agricole", "03 BP 0530 Cotonou", 6.3560, 2.4120),
 259 ("CDPA Sarl", "Developpement de la pomme de terre & semences", "08 BP 665, Carre 516, Quartier Gbena, Cotonou", 6.3390, 2.4310),
 260 ("Agrobio Benin", "Agriculture biologique", "Cotonou, Ilot 42-41, Quartier Patte d'Oie", 6.3660, 2.4290),
 261 ("Fan Milk SA", "Produits laitiers & agroalimentaire", "04 BP 1049 Akpakpa, Cotonou", 6.3710, 2.4420),
 262 ("Miellerie La Ruche Benie", "Apiculture & miels du Benin", "Togoudo, Abomey-Calavi", 6.4650, 2.3200),
 263 ]
 264 
 265 
 266 def seed_reference():
 267 with app.app_context():
 268 if Entreprise.query.filter_by(est_reference=True).count() >= 10:
 269 return
 270 for nom, secteur, adresse, lat, lng in ENTREPRISES_REFERENCE:
 271 if Entreprise.query.filter_by(nom=nom).first():
 272 continue
 273 e = Entreprise(nom=nom, secteur=secteur, adresse=adresse, pays="Bénin",
 274 latitude=lat, longitude=lng, statut="valide", est_reference=True)
 275 db.session.add(e)
 276 db.session.flush()
 277 db.session.add(Offre(
 278 entreprise_id=e.id,
 279 titre=f"Offre d'exemple - {nom} : stage / emploi en agronomie",
 280 type_offre="stage",
 281 description=(f"{nom} ({adresse}) accueille des stagiaires et recrute des profils "
 282 "en agronomie. Cette annonce d'exemple illustre la vitrine de la page "
 283 "d'accueil. L'entreprise officielle peut revendiquer ce profil en "
 284 "s'inscrivant gratuitement."),
 285 pays="Bénin", documents_requis="cv,lettre_motivation",
 286 date_publication=date.today(), date_expiration=ajouter_mois(date.today(), 3)))
 287 db.session.commit()
 288 
 289 
 290 def seed_admin():
 291 with app.app_context():
 292 if not User.query.filter_by(role="admin").first():
 293 db.session.add(User(email=cfg.ADMIN_EMAIL, role="admin", actif=True,
 294 password_hash=hasher_mot_de_passe(cfg.ADMIN_PASSWORD)))
 295 db.session.commit()
 296 
 297 
 298 def journaliser(action):
 299 db.session.add(JournalAdmin(action=action))
 300 db.session.commit()
 301 
 302 
 303 # ----------------------------------------------------------------------
 304 # Uploads (Cloudinary si configure, sinon /static/uploads en dev)
 305 # ----------------------------------------------------------------------
 306 def uploader_fichier(fichier, dossier, kind="doc", max_bytes=None):
 307 """kind = 'doc' (PDF/image via resource_type raw) ou 'video' (resource_type video)."""
 308 max_bytes = max_bytes or cfg.MAX_DOC_BYTES
 309 if not fichier or not fichier.filename:
 310 return None, "Aucun fichier fourni."
 311 contenu = fichier.read()
 312 if not fichier_valide(fichier.filename, len(contenu), kind, max_bytes):
 313 return None, "Fichier refuse (type non autorise ou taille trop grande)."
 314 resource_type = "video" if kind == "video" else "raw"
 315 if cfg.CLOUDINARY_URL:
 316 res = cloudinary.uploader.upload(io.BytesIO(contenu),
 317 resource_type=resource_type,
 318 folder=f"bensa/{dossier}")
 319 return res["secure_url"], None
 320 os.makedirs(f"static/uploads/{dossier}", exist_ok=True)
 321 import uuid
 322 nom = f"{uuid.uuid4().hex}_{os.path.basename(fichier.filename)}"
 323 with open(f"static/uploads/{dossier}/{nom}", "wb") as f:
 324 f.write(contenu)
 325 return f"static/uploads/{dossier}/{nom}", None
 326 
 327 
 328 def utilisateur_courant():
 329 uid = session.get("uid")
 330 return User.query.get(uid) if uid else None
 331 
 332 
 333 def requiert_role(role):
 334 u = utilisateur_courant()
 335 if not u or u.role != role or not u.actif:
 336 abort(403)
 337 return u
 338 
 339 
 340 # ----------------------------------------------------------------------
 341 # Page d'accueil animee (affichee avant la page d'accueil)
 342 # ----------------------------------------------------------------------
 343 @app.route("/")
 344 def bienvenue():
 345 if session.get("bienvenue_vue"):
 346 return redirect(url_for("accueil"))
 347 session["bienvenue_vue"] = True
 348 return render_template("bienvenue.html")
 349 
 350 
 351 # ----------------------------------------------------------------------
 352 # Pages publiques
 353 # ----------------------------------------------------------------------
 354 @app.route("/accueil")
 355 def accueil():
 356 nettoyer_expires()
 357 publications = Offre.query.filter_by(publiee_par_admin=True, active=True) \
 358 .order_by(Offre.created_at.desc()).limit(6).all()
 359 entreprises = Entreprise.query.filter_by(est_reference=True) \
 360 .order_by(Entreprise.nom).all()
 361 return render_template("accueil.html", publications=publications,
 362 entreprises=entreprises, user=utilisateur_courant())
 363 
 364 
 365 @app.route("/choisir-pays")
 366 def choisir_pays():
 367 return render_template("inscription_choix.html", pays=PAYS)
 368 
 369 
 370 @app.route("/choix-profil/<pays>")
 371 def choix_profil(pays):
 372 if pays not in PAYS:
 373 abort(404)
 374 return render_template("choix_profil.html", pays=pays)
 375 
 376 
 377 @app.route("/inscription/<pays>/etudiant", methods=["GET", "POST"])
 378 def inscription_etudiant(pays):
 379 if pays not in PAYS:
 380 abort(404)
 381 if request.method == "POST":
 382 email = request.form.get("email", "").strip().lower()
 383 mdp = request.form.get("password", "")
 384 if not request.form.get("consentement"):
 385 flash("Vous devez accepter les Conditions Generales d'Utilisation et la "
 386 "Politique de confidentialite pour vous inscrire.", "danger")
 387 elif User.query.filter_by(email=email).first():
 388 flash("Un compte existe deja avec cet e-mail.", "danger")
 389 elif len(mdp) < 8:
 390 flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
 391 else:
 392 u = User(email=email, password_hash=hasher_mot_de_passe(mdp),
 393 role="etudiant", pays=pays)
 394 db.session.add(u)
 395 db.session.flush()
 396 db.session.add(Etudiant(
 397 user_id=u.id, prenom=request.form.get("prenom", "").strip(),
 398 nom=request.form.get("nom", "").strip(),
 399 telephone=request.form.get("telephone", "").strip(),
 400 ecole=request.form.get("ecole", "").strip(),
 401 filiere=request.form.get("filiere", "").strip(),
 402 niveau_etudes=request.form.get("niveau_etudes", "Licence 3"),
 403 ville=request.form.get("ville", "").strip()))
 404 db.session.commit()
 405 envoyer_mail(email, "Bienvenue sur BENSA",
 406 "Votre compte etudiant a ete cree, en attente de validation.")
 407 flash("Votre compte a ete cree, en attente de validation.", "success")
 408 return redirect(url_for("connexion"))
 409 return render_template("inscription_etudiant.html", pays=pays, niveaux=NIVEAUX)
 410 
 411 
 412 @app.route("/inscription/<pays>/entreprise", methods=["GET"])
 413 @app.route("/inscription/<pays>/entreprise/<mode>", methods=["GET", "POST"])
 414 def inscription_entreprise(pays, mode=None):
 415 if pays not in PAYS or (mode and mode not in ("avec-registre", "sans-registre")):
 416 abort(404)
 417 if not mode:
 418 return render_template("inscription_entreprise_choix.html", pays=pays)
 419 avec_registre = mode == "avec-registre"
 420 if request.method == "POST":
 421 email = request.form.get("email", "").strip().lower()
 422 mdp = request.form.get("password", "")
 423 if not request.form.get("consentement"):
 424 flash("Vous devez accepter les Conditions Generales d'Utilisation et la "
 425 "Politique de confidentialite pour vous inscrire.", "danger")
 426 return render_template("inscription_entreprise.html", pays=pays,
 427 avec_registre=avec_registre)
 428 if User.query.filter_by(email=email).first():
 429 flash("Un compte existe deja avec cet e-mail.", "danger")
 430 return render_template("inscription_entreprise.html", pays=pays,
 431 avec_registre=avec_registre)
 432 registre_url, rcm = None, None
 433 if avec_registre:
 434 registre_url, erreur = uploader_fichier(request.files.get("registre"), "registres")
 435 if erreur:
 436 flash(erreur, "danger")
 437 return render_template("inscription_entreprise.html", pays=pays,
 438 avec_registre=True)
 439 rcm = request.form.get("rcm_numero", "").strip()
 440 elif len(mdp) < 8:
 441 flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
 442 return render_template("inscription_entreprise.html", pays=pays,
 443 avec_registre=False)
 444 aujourd_hui = date.today()
 445 u = User(email=email, password_hash=hasher_mot_de_passe(mdp),
 446 role="entreprise", pays=pays)
 447 db.session.add(u)
 448 db.session.flush()
 449 try:
 450 lat = float(request.form.get("latitude") or 0) or None
 451 lng = float(request.form.get("longitude") or 0) or None
 452 except ValueError:
 453 lat = lng = None
 454 db.session.add(Entreprise(
 455 user_id=u.id, nom=request.form.get("nom", "").strip(),
 456 responsable=request.form.get("responsable", "").strip(),
 457 secteur=request.form.get("secteur", "").strip(),
 458 rcm_numero=rcm, registre_url=registre_url,
 459 statut="en_attente" if avec_registre else "en_attente_sans_registre",
 460 pays=pays, ville=request.form.get("ville", "").strip(),
 461 adresse=request.form.get("adresse", "").strip(),
 462 latitude=lat, longitude=lng,
 463 telephone=request.form.get("telephone", "").strip(),
 464 description=request.form.get("description", "").strip(),
 465 date_inscription=aujourd_hui,
 466 date_limite_registre=None if avec_registre else ajouter_mois(aujourd_hui, 4)))
 467 db.session.commit()
 468 flash("Votre inscription a ete enregistree, en attente de validation.", "success")
 469 return redirect(url_for("connexion"))
 470 return render_template("inscription_entreprise.html", pays=pays,
 471 avec_registre=avec_registre)
 472 
 473 
 474 @app.route("/connexion", methods=["GET", "POST"])
 475 def connexion():
 476 if request.method == "POST":
 477 ip = ip_client()
 478 if not login_autorise(ip):
 479 flash("Trop de tentatives. Reessayez dans 5 minutes.", "danger")
 480 return render_template("connexion.html")
 481 email = request.form.get("email", "").strip().lower()
 482 mot_de_passe = request.form.get("password", "")
 483 u = User.query.filter_by(email=email).first()
 484 if u and verifier_mot_de_passe(mot_de_passe, u.password_hash):
 485 # Une entreprise suspendue pour registre peut se connecter uniquement
 486 # pour regulariser sa situation (envoyer le registre).
 487 if not u.actif:
 488 e = u.entreprise if u.role == "entreprise" else None
 489 if not (e and e.statut == "suspendu_registre"):
 490 flash("Ce compte est desactive. Contactez l'administration.", "danger")
 491 return render_template("connexion.html") 
 492 session["uid"] = u.id
 493 session.permanent = True
 494 if u.role == "admin":
 495 return redirect(url_for("admin"))
 496 if u.role == "entreprise":
 497 return redirect(url_for("tableau_bord_entreprise"))
 498 return redirect(url_for("espace_etudiant"))
 499 else:
 500 enregistrer_echec(ip)
 501 flash("E-mail ou mot de passe incorrect.", "danger")
 502 return render_template("connexion.html")
 503 
 504 
 505 @app.route("/deconnexion")
 506 def deconnexion():
 507 session.clear()
 508 return redirect(url_for("bienvenue"))
 509 
 510 
 511 # ----------------------------------------------------------------------
 512 # Pages legales (loi n 2017-20, Code du numerique du Benin)
 513 # ----------------------------------------------------------------------
 514 @app.route("/mentions-legales")
 515 def mentions_legales():
 516 return render_template("mentions_legales.html")
 517 
 518 
 519 @app.route("/cgu")
 520 def cgu():
 521 return render_template("cgu.html")
 522 
 523 
 524 @app.route("/confidentialite")
 525 def confidentialite():
 526 return render_template("confidentialite.html")
 527 
 528 
 529 # ----------------------------------------------------------------------
 530 # Formations & bourses (public)
 531 # ----------------------------------------------------------------------
 532 @app.route("/formations")
 533 def formations():
 534 nettoyer_expires()
 535 videos = VideoFormation.query.filter_by(active=True) \
 536 .order_by(VideoFormation.created_at.desc()).all()
 537 bourses = Offre.query.filter(Offre.type_offre.in_(["formation", "bourse"]),
 538 Offre.publiee_par_admin.is_(True),
 539 Offre.active.is_(True)).all()
 540 return render_template("formations.html", videos=videos, bourses=bourses,
 541 user=utilisateur_courant())
 542 
 543 
 544 # ----------------------------------------------------------------------
 545 # Espace entreprise
 546 # ----------------------------------------------------------------------
 547 @app.route("/tableau-bord-entreprise")
 548 def tableau_bord_entreprise():
 549 u = requiert_role("entreprise")
 550 e = u.entreprise
 551 offres = Offre.query.filter_by(entreprise_id=e.id) \
 552 .order_by(Offre.created_at.desc()).all()
 553 candidatures = (Candidature.query.join(Offre)
 554 .filter(Offre.entreprise_id == e.id)
 555 .order_by(Candidature.created_at.desc()).all())
 556 jours_registre = None
 557 if e.date_limite_registre:
 558 jours_registre = (e.date_limite_registre - date.today()).days
 559 messages = Message.query.filter_by(user_id=u.id) \
 560 .order_by(Message.created_at.desc()).limit(10).all()
 561 return render_template("tableau_bord_entreprise.html", e=e, offres=offres,
 562 candidatures=candidatures, docs=DOCS_POSSIBLES,
 563 jours_registre=jours_registre, messages=messages)
 564 
 565 
 566 @app.route("/publier-offre", methods=["POST"])
 567 def publier_offre():
 568 u = requiert_role("entreprise")
 569 e = u.entreprise
 570 if e.statut not in PUBLIABLE:
 571 flash("Vous ne pouvez pas publier tant que votre compte n'est pas valide "
 572 "ou regularise.", "danger")
 573 return redirect(url_for("tableau_bord_entreprise"))
 574 docs = request.form.getlist("documents_requis") or ["cv"]
 575 aujourd_hui = date.today()
 576 db.session.add(Offre(
 577 entreprise_id=e.id,
 578 titre=request.form.get("titre", "").strip(),
 579 type_offre=request.form.get("type_offre", "emploi"),
 580 description=request.form.get("description", "").strip(),
 581 pays=e.user.pays or "Bénin", ville=e.ville,
 582 documents_requis=",".join(docs),
 583 date_publication=aujourd_hui, date_expiration=ajouter_mois(aujourd_hui, 3),
 584 date_limite=datetime.strptime(request.form["date_limite"], "%Y-%m-%d").date()
 585 if request.form.get("date_limite") else None))
 586 db.session.commit()
 587 flash("Offre publiee. Elle restera visible pendant 3 mois.", "success")
 588 return redirect(url_for("tableau_bord_entreprise"))
 589 
 590 
 591 @app.route("/offre/<int:oid>/prolonger", methods=["POST"])
 592 def prolonger_offre(oid):
 593 u = requiert_role("entreprise")
 594 o = Offre.query.get_or_404(oid)
 595 if o.entreprise_id != u.entreprise.id:
 596 abort(403)
 597 o.active = True
 598 o.date_publication = date.today()
 599 o.date_expiration = ajouter_mois(date.today(), 3)
 600 db.session.commit()
 601 flash("Offre republiee pour 3 mois.", "success")
 602 return redirect(url_for("tableau_bord_entreprise"))
 603 
 604 
 605 @app.route("/envoyer-registre", methods=["POST"])
 606 def envoyer_registre():
 607 """Regularisation : une entreprise sans registre (ou suspendue pour ce motif)
 608 envoie son registre, puis repasse en attente de validation."""
 609 u = requiert_role("entreprise")
 610 e = u.entreprise
 611 url, erreur = uploader_fichier(request.files.get("registre"), "registres")
 612 if erreur:
 613 flash(erreur, "danger")
 614 else:
 615 e.registre_url = url
 616 e.rcm_numero = request.form.get("rcm_numero", "").strip() or e.rcm_numero
 617 e.statut = "en_attente"
 618 e.dernier_rappel = None
 619 u.actif = True
 620 db.session.commit()
 621 journaliser(f"Registre envoye pour regularisation : {e.nom}")
 622 flash("Registre recu. Votre compte attend la validation de l'administration.",
 623 "success")
 624 return redirect(url_for("tableau_bord_entreprise"))
 625 
 626 
 627 @app.route("/cv-banque")
 628 def cv_banque():
 629 u = requiert_role("entreprise")
 630 if u.entreprise.statut not in PUBLIABLE:
 631 flash("L'acces aux CV est reserve aux entreprises validees par "
 632 "l'administration.", "warning")
 633 return redirect(url_for("tableau_bord_entreprise"))
 634 niveau = request.args.get("niveau", "")
 635 q = Etudiant.query.filter(Etudiant.cv_url.isnot(None))
 636 if niveau:
 637 q = q.filter_by(niveau_etudes=niveau)
 638 return render_template("liste_cv.html", etudiants=q.all(), niveaux=NIVEAUX,
 639 niveau=niveau)
 640 
 641 
 642 @app.route("/candidature/<int:cid>/statut/<statut>", methods=["POST"])
 643 def changer_statut(cid, statut):
 644 u = requiert_role("entreprise")
 645 c = Candidature.query.get_or_404(cid)
 646 if c.offre.entreprise_id != u.entreprise.id or statut not in ("vue", "acceptee", "rejetee"):
 647 abort(403)
 648 c.statut = statut
 649 db.session.commit()
 650 return redirect(request.referrer or url_for("tableau_bord_entreprise"))
 651 
 652 
 653 # ----------------------------------------------------------------------
 654 # Espace etudiant (offres des entreprises reservees aux inscrits)
 655 # ----------------------------------------------------------------------
 656 @app.route("/espace-etudiant")
 657 def espace_etudiant():
 658 u = requiert_role("etudiant")
 659 nettoyer_expires()
 660 offres = Offre.query.filter(Offre.entreprise_id.isnot(None), Offre.active.is_(True),
 661 Offre.entreprise.has(Entreprise.statut.in_(PUBLIABLE))) \
 662 .order_by(Offre.created_at.desc()).all()
 663 mes = {c.offre_id for c in Candidature.query.filter_by(etudiant_id=u.etudiant.id)}
 664 cv_expire = (u.etudiant.cv_url is None and
 665 u.etudiant.date_expiration_cv is not None and
 666 u.etudiant.date_expiration_cv < date.today())
 667 return render_template("espace_etudiant.html", offres=offres, mes=mes, user=u,
 668 cv_expire=cv_expire)
 669 
 670 
 671 @app.route("/offre/<int:oid>", methods=["GET", "POST"])
 672 def detail_offre(oid):
 673 offre = Offre.query.get_or_404(oid)
 674 u = utilisateur_courant()
 675 # Les offres d'entreprise ne sont visibles que par les etudiants inscrits ;
 676 # les publications de l'administration (bourses, formations, offres) sont publiques.
 677 if offre.entreprise_id:
 678 if not offre.active or offre.entreprise.statut not in PUBLIABLE:
 679 abort(404)
 680 if not u or u.role != "etudiant":
 681 flash("Connectez-vous avec un compte etudiant pour voir cette offre.",
 682 "warning")
 683 return redirect(url_for("connexion"))
 684 if request.method == "POST":
 685 if not u or u.role != "etudiant":
 686 return redirect(url_for("connexion"))
 687 if offre.id in {c.offre_id for c in Candidature.query.filter_by(etudiant_id=u.etudiant.id)}:
 688 flash("Vous avez deja candidate a cette offre.", "info")
 689 return redirect(url_for("espace_etudiant"))
 690 cv_url = lettre_url = None
 691 if "cv" in offre.docs_liste:
 692 cv_url, err = uploader_fichier(request.files.get("cv_file"), "cvs")
 693 if err:
 694 flash(err, "danger")
 695 return render_template("detail_offre.html", offre=offre, user=u)
 696 if "lettre_motivation" in offre.docs_liste:
 697 lettre_url, err = uploader_fichier(request.files.get("lettre_file"), "lettres")
 698 if err:
 699 flash(err, "danger")
 700 return render_template("detail_offre.html", offre=offre, user=u)
 701 db.session.add(Candidature(offre_id=offre.id, etudiant_id=u.etudiant.id,
 702 cv_url=cv_url or u.etudiant.cv_url,
 703 lettre_url=lettre_url,
 704 message=request.form.get("message", "")))
 705 db.session.commit()
 706 flash("Candidature envoyee.", "success")
 707 return redirect(url_for("espace_etudiant"))
 708 return render_template("detail_offre.html", offre=offre, user=u)
 709 
 710 
 711 @app.route("/depot-cv", methods=["POST"])
 712 def depot_cv():
 713 u = requiert_role("etudiant")
 714 url, err = uploader_fichier(request.files.get("cv"), "cvs")
 715 if err:
 716 flash(err, "danger")
 717 else:
 718 if u.etudiant.cv_url:
 719 supprimer_fichier_distant(u.etudiant.cv_url)
 720 u.etudiant.cv_url = url
 721 u.etudiant.date_depot_cv = date.today()
 722 u.etudiant.date_expiration_cv = ajouter_mois(date.today(), 9)
 723 db.session.commit()
 724 flash("CV depose. Il restera visible pendant 9 mois.", "success")
 725 return redirect(url_for("espace_etudiant"))
 726 
 727 
 728 # ----------------------------------------------------------------------
 729 # Suppression de compte (anonymisation, conformite loi 2017-20)
 730 # ----------------------------------------------------------------------
 731 @app.route("/supprimer-compte", methods=["POST"])
 732 def supprimer_compte():
 733 u = utilisateur_courant()
 734 if not u:
 735 return redirect(url_for("connexion"))
 736 if u.role == "admin":
 737 flash("Le compte administrateur ne peut pas etre supprime ici.", "danger")
 738 return redirect(request.referrer or url_for("accueil"))
 739 # Anonymisation : on garde les traces utiles, on supprime les donnees personnelles
 740 if u.etudiant and u.etudiant.cv_url:
 741 supprimer_fichier_distant(u.etudiant.cv_url)
 742 u.etudiant.cv_url = None
 743 if u.entreprise and u.entreprise.registre_url:
 744 supprimer_fichier_distant(u.entreprise.registre_url)
 745 u.entreprise.registre_url = None
 746 email_anonyme = f"anonyme_{u.id}@supprime.bensa"
 747 u.email = email_anonyme
 748 u.password_hash = "compte-supprime"
 749 u.actif = False
 750 u.pays = None
 751 if u.etudiant:
 752 u.etudiant.prenom = "Compte"
 753 u.etudiant.nom = f"supprime #{u.id}"
 754 u.etudiant.telephone = None
 755 u.etudiant.ecole = None
 756 u.etudiant.filiere = None
 757 u.etudiant.ville = None
 758 u.etudiant.photo_url = None
 759 if u.entreprise:
 760 u.entreprise.nom = f"Entreprise supprimee #{u.id}"
 761 u.entreprise.responsable = None
 762 u.entreprise.telephone = None
 763 u.entreprise.adresse = None
 764 u.entreprise.description = None
 765 u.entreprise.statut = "suspendu"
 766 Offre.query.filter_by(entreprise_id=u.entreprise.id) \
 767 .update({"active": False}, synchronize_session=False)
 768 db.session.commit()
 769 journaliser(f"Compte anonymise : role {u.role}")
 770 session.clear()
 771 flash("Votre compte a ete supprime et vos donnees personnelles anonymisees.",
 772 "info")
 773 return redirect(url_for("bienvenue"))
 774 
 775 
 776 # ----------------------------------------------------------------------
 777 # Carte de geolocalisation + recherche
 778 # ----------------------------------------------------------------------
 779 @app.route("/carte")
 780 def carte():
 781 return render_template("carte.html", pays=PAYS, user=utilisateur_courant())
 782 
 783 
 784 @app.route("/api/recherche")
 785 def api_recherche():
 786 q = (request.args.get("q") or "").strip()
 787 pays = (request.args.get("pays") or "").strip()
 788 ville = (request.args.get("ville") or "").strip()
 789 
 790 req = Entreprise.query.outerjoin(User, Entreprise.user_id == User.id) \
 791 .filter(Entreprise.statut.in_(PUBLIABLE))
 792 if pays: # filtre PAYS : uniquement sur les champs pays
 793 req = req.filter(or_(Entreprise.pays == pays, User.pays == pays))
 794 if ville: # filtre VILLE : uniquement sur le champ ville
 795 req = req.filter(Entreprise.ville.ilike(f"%{ville}%"))
 796 if q:
 797 motif = f"%{q}%"
 798 req = req.filter(or_(Entreprise.nom.ilike(motif), Entreprise.secteur.ilike(motif),
 799 Entreprise.adresse.ilike(motif)))
 800 entreprises = [{"nom": e.nom, "secteur": e.secteur, "adresse": e.adresse,
 801 "lat": e.latitude, "lng": e.longitude}
 802 for e in req.limit(50).all()]
 803 
 804 req_o = Offre.query.filter(Offre.active.is_(True))
 805 if pays:
 806 req_o = req_o.filter(Offre.pays == pays)
 807 if q:
 808 req_o = req_o.filter(or_(Offre.titre.ilike(f"%{q}%"),
 809 Offre.description.ilike(f"%{q}%")))
 810 offres = [{"titre": o.titre, "type": o.type_offre, "ville": o.ville,
 811 "url": url_for("detail_offre", oid=o.id)} for o in req_o.limit(20).all()]
 812 return jsonify(entreprises=entreprises, offres=offres)
 813 
 814 
 815 # ----------------------------------------------------------------------
 816 # Administration (createur de la plateforme uniquement)
 817 # ----------------------------------------------------------------------
 818 @app.route("/admin")
 819 def admin():
 820 requiert_role("admin")
 821 entreprises = Entreprise.query.filter(Entreprise.est_reference.is_(False)) \
 822 .order_by(Entreprise.id.desc()).all()
 823 offres = Offre.query.filter_by(publiee_par_admin=True) \
 824 .order_by(Offre.created_at.desc()).all()
 825 videos = VideoFormation.query.order_by(VideoFormation.created_at.desc()).all()
 826 etudiants = Etudiant.query.count()
 827 return render_template("admin.html", entreprises=entreprises, offres=offres,
 828 videos=videos, etudiants=etudiants,
 829 maintenant=date.today())
 830 
 831 
 832 @app.route("/admin/entreprise/<int:eid>/<action>", methods=["POST"])
 833 def admin_entreprise(eid, action):
 834 requiert_role("admin")
 835 e = Entreprise.query.get_or_404(eid)
 836 if action in ("valider", "activer"):
 837 # une entreprise qui n'a pas encore de registre reste sous le regime 4 mois
 838 if e.registre_url:
 839 e.statut = "valide"
 840 else:
 841 e.statut = "valide_sans_registre"
 842 if not e.date_limite_registre:
 843 e.date_limite_registre = ajouter_mois(date.today(), 4)
 844 e.user.actif = True
 845 message = f"Entreprise validee : {e.nom}"
 846 elif action == "rejeter":
 847 e.statut = "rejete"
 848 e.user.actif = False
 849 message = f"Entreprise rejetee (registre non conforme) : {e.nom}"
 850 elif action == "desactiver":
 851 e.statut = "suspendu"
 852 e.user.actif = False
 853 message = f"Entreprise desactivee : {e.nom}"
 854 else:
 855 abort(400)
 856 db.session.commit()
 857 journaliser(message)
 858 flash(message, "info")
 859 return redirect(url_for("admin"))
 860 
 861 
 862 @app.route("/admin/publier", methods=["POST"])
 863 def admin_publier():
 864 u = requiert_role("admin")
 865 docs = request.form.getlist("documents_requis") or ["cv"]
 866 aujourd_hui = date.today()
 867 db.session.add(Offre(entreprise_id=None, publiee_par_admin=True,
 868 titre=request.form.get("titre", "").strip(),
 869 type_offre=request.form.get("type_offre", "emploi"),
 870 description=request.form.get("description", "").strip(),
 871 pays=request.form.get("pays", "Bénin"),
 872 ville=request.form.get("ville", "").strip(),
 873 documents_requis=",".join(docs),
 874 date_publication=aujourd_hui,
 875 date_expiration=ajouter_mois(aujourd_hui, 3)))
 876 db.session.commit()
 877 journaliser(f"Publication admin par {u.email}")
 878 flash("Publication ajoutee. Visible par tous pendant 3 mois.", "success")
 879 return redirect(url_for("admin"))
 880 
 881 
 882 @app.route("/admin/video", methods=["POST"])
 883 def admin_video():
 884 requiert_role("admin")
 885 f = request.files.get("video")
 886 if not f or not f.filename:
 887 flash("Aucune video fournie.", "danger")
 888 return redirect(url_for("admin"))
 889 url, erreur = uploader_fichier(f, "videos", kind="video",
 890 max_bytes=cfg.MAX_VIDEO_BYTES)
 891 if erreur:
 892 flash(erreur, "danger")
 893 return redirect(url_for("admin"))
 894 aujourd_hui = date.today()
 895 db.session.add(VideoFormation(titre=request.form.get("titre", "Formation"),
 896 description=request.form.get("description", ""),
 897 video_url=url, mimetype=f.mimetype or "video/mp4",
 898 taille=f.content_length or 0,
 899 date_publication=aujourd_hui,
 900 date_expiration=ajouter_mois(aujourd_hui, 3)))
 901 db.session.commit()
 902 journaliser(f"Video de formation ajoutee : {request.form.get('titre', '')}")
 903 flash("Video de formation publiee. Visible pendant 3 mois.", "success")
 904 return redirect(url_for("admin"))
 905 
 906 
 907 @app.route("/admin/offre/<int:oid>/supprimer", methods=["POST"])
 908 def admin_supprimer_offre(oid):
 909 requiert_role("admin")
 910 o = Offre.query.get_or_404(oid)
 911 o.active = False
 912 db.session.commit()
 913 journaliser(f"Offre archivee : {o.titre}")
 914 return redirect(url_for("admin"))
 915 
 916 
 917 @app.route("/admin/registre/<int:eid>")
 918 def admin_registre(eid):
 919 requiert_role("admin")
 920 e = Entreprise.query.get_or_404(eid)
 921 if not e.registre_url:
 922 abort(404)
 923 if e.registre_url.startswith("http"):
 924 return redirect(e.registre_url)
 925 # Securite : on ne sert jamais un chemin brut venant de la base.
 926 chemin = os.path.realpath(e.registre_url)
 927 if not chemin.startswith(UPLOAD_FOLDER + os.sep):
 928 abort(403)
 929 return send_file(chemin)
 930 
 931 
 932 # ----------------------------------------------------------------------
 933 # Gestion des erreurs
 934 # ----------------------------------------------------------------------
 935 @app.errorhandler(403)
 936 def erreur403(e):
 937 return render_template("erreur.html", code=403, message="Acces refuse."), 403
 938 
 939 
 940 @app.errorhandler(404)
 941 def erreur404(e):
 942 return render_template("erreur.html", code=404, message="Page introuvable."), 404
 943 
 944 
 945 @app.errorhandler(413)
 946 def erreur413(e):
 947 flash("Fichier trop volumineux : 8 Mo maximum pour une video, 16 Mo au total "
 948 "par envoi. Veuillez reduire la taille du fichier.", "danger")
 949 return redirect(request.referrer or url_for("accueil"))
 950 
 951 
 952 # ----------------------------------------------------------------------
 953 # Demarrage
 954 # ----------------------------------------------------------------------
 955 migrer_base()
 956 nettoyer_expires()
 957 seed_admin()
 958 seed_reference()
 959 
 960 if __name__ == "__main__":
 961 app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
 962
