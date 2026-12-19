# -*- coding: utf-8 -*-
"""BENSA v2.1 - Plateforme de mise en relation entreprises agricoles <-> etudiants en agronomie.
Flask + PostgreSQL (Render) + Cloudinary (CV, photos, registres, videos).
Securite : hachage Werkzeug, ORM SQLAlchemy (anti-injection SQL), CSRF Flask-WTF,
limitation des tentatives de connexion, verrou consultatif PostgreSQL pour la migration.
"""
import io
import os
from datetime import date, datetime
from urllib.parse import urlparse

import cloudinary
import cloudinary.uploader
from dateutil.relativedelta import relativedelta
from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, send_file, abort, jsonify)
from flask_wtf import CSRFProtect
from sqlalchemy import or_, text

import config as cfg
from models import (db, User, Etudiant, Entreprise, Offre, Candidature,
                    VideoFormation, Message, JournalAdmin, now)
from security import (hasher_mot_de_passe, verifier_mot_de_passe, login_autorise,
                      enregistrer_echec, fichier_valide, ip_client)
from email_utils import envoyer_mail

# ----------------------------------------------------------------------
# Application
# ----------------------------------------------------------------------
app = Flask(__name__)
app.secret_key = cfg.SECRET_KEY
app.config["SQLALCHEMY_DATABASE_URI"] = cfg.SQLALCHEMY_DATABASE_URI
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = cfg.SQLALCHEMY_ENGINE_OPTIONS
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 Mo max par requete
UPLOAD_FOLDER = os.path.abspath("static/uploads")
db.init_app(app)
csrf = CSRFProtect(app)

if cfg.CLOUDINARY_URL:
    cloudinary.config(secure=True)

NIVEAUX = cfg.NIVEAUX
PAYS = cfg.PAYS
DOCS_POSSIBLES = [("cv", "CV"), ("lettre_motivation", "Lettre de motivation"),
                  ("releves", "Releves de notes"), ("diplomes", "Diplomes")]

# Statuts qui autorisent la publication d'offres
PUBLIABLE = ("valide", "valide_sans_registre")


def ajouter_mois(d, n):
    return d + relativedelta(months=n)


# ----------------------------------------------------------------------
# Migration NON destructive protegee par un verrou consultatif PostgreSQL
# ----------------------------------------------------------------------
VERROU_MIGRATION = 841002  # identifiant arbitraire du verrou pg_advisory_lock


def migrer_base():
    """Cree les tables manquantes et AJOUTE les colonnes v2.1 si absentes.
    Protege par pg_advisory_lock : avec plusieurs workers Gunicorn, un seul
    worker migre a la fois. Ne supprime jamais de table ni de donnee."""
    with app.app_context():
        engine = db.engine
        if engine.dialect.name == "postgresql":
            conn = engine.connect()
            conn.execute(text(f"SELECT pg_advisory_lock({VERROU_MIGRATION})"))
            try:
                _migrer_tables(conn)
            finally:
                conn.execute(text(f"SELECT pg_advisory_unlock({VERROU_MIGRATION})"))
                conn.close()
        else:
            _migrer_tables(engine.connect())


def _migrer_tables(conn):
    try:
        db.create_all()
        conn.commit()
    except Exception:
        conn.rollback()
    from sqlalchemy import inspect
    insp = inspect(db.engine)

    # CORRECTION (04/12/2026) : "ville" (entreprises, etudiants, offres) et
    # "date_limite" (offres) ont ete ajoutees au modele mais manquaient ici ;
    # sans cette ligne, une base deja existante n'aurait jamais recu ces
    # colonnes et le code plantait avec "column ... does not exist".
    ajouts = {
        "users": [
            ("role", "VARCHAR(20) DEFAULT 'etudiant' NOT NULL"),
            ("actif", "BOOLEAN DEFAULT TRUE"),
            ("pays", "VARCHAR(60)"),
        ],
        "entreprises": [
            ("rcm_numero", "VARCHAR(80)"),
            ("registre_url", "VARCHAR(400)"),
            ("statut", "VARCHAR(30) DEFAULT 'valide'"),
            ("pays", "VARCHAR(60)"),
            ("ville", "VARCHAR(120)"),
            ("responsable", "VARCHAR(160)"),
            ("latitude", "FLOAT"),
            ("longitude", "FLOAT"),
            ("est_reference", "BOOLEAN DEFAULT FALSE"),
            ("site_web", "VARCHAR(250)"),
            ("date_inscription", "DATE"),
            ("date_limite_registre", "DATE"),
            ("dernier_rappel", "VARCHAR(5)"),
        ],
        "etudiants": [
            ("niveau_etudes", "VARCHAR(30) DEFAULT 'Licence 3'"),
            ("date_depot_cv", "DATE"),
            ("date_expiration_cv", "DATE"),
            ("ville", "VARCHAR(120)"),
        ],
        "offres": [
            ("publiee_par_admin", "BOOLEAN DEFAULT FALSE"),
            ("documents_requis", "VARCHAR(120) DEFAULT 'cv'"),
            ("type_offre", "VARCHAR(30) DEFAULT 'emploi'"),
            ("date_publication", "DATE"),
            ("date_expiration", "DATE"),
            ("ville", "VARCHAR(120)"),
            ("date_limite", "DATE"),
        ],
        "video_formations": [
            ("video_url", "VARCHAR(500)"),
            ("date_publication", "DATE"),
            ("date_expiration", "DATE"),
            ("active", "BOOLEAN DEFAULT TRUE"),
        ],
    }
    for table, colonnes in ajouts.items():
        if not insp.has_table(table):
            continue
        existantes = {c["name"] for c in insp.get_columns(table)}
        for nom, definition in colonnes:
            if nom in existantes:
                continue
            for _ in range(3):  # nouvelle tentative si un autre worker vient de l'ajouter
                try:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{nom}" {definition}'))
                    conn.commit()
                    break
                except Exception:
                    conn.rollback()
                    if nom in {c["name"] for c in inspect(db.engine).get_columns(table)}:
                        break


# ----------------------------------------------------------------------
# Nettoyage automatique des contenus expires (offres 3 mois, CV 9 mois,
# delai de 4 mois pour le registre de commerce des entreprises sans registre)
#
# CORRECTION (03/12/2026) : protege desormais par un verrou consultatif
# PostgreSQL distinct de celui de migrer_base(), pour eviter que plusieurs
# workers Gunicorn n'executent ce nettoyage en meme temps (ce qui pouvait
# generer des messages de rappel en double pour une meme entreprise).
# ----------------------------------------------------------------------
VERROU_NETTOYAGE = 841003  # identifiant different de VERROU_MIGRATION (841002)


def nettoyer_expires():
    with app.app_context():
        engine = db.engine
        if engine.dialect.name == "postgresql":
            conn = engine.connect()
            conn.execute(text(f"SELECT pg_advisory_lock({VERROU_NETTOYAGE})"))
            try:
                _nettoyer_expires_impl()
            finally:
                conn.execute(text(f"SELECT pg_advisory_unlock({VERROU_NETTOYAGE})"))
                conn.close()
        else:
            _nettoyer_expires_impl()


def _nettoyer_expires_impl():
    aujourd_hui = date.today()

    # 1) offres expirees apres 3 mois : archivage (active=False, pas de suppression)
    Offre.query.filter(Offre.active.is_(True),
                       Offre.date_expiration.isnot(None),
                       Offre.date_expiration < aujourd_hui) \
               .update({"active": False}, synchronize_session=False)

    # 2) videos de formation expirees apres 3 mois
    VideoFormation.query.filter(VideoFormation.active.is_(True),
                                VideoFormation.date_expiration.isnot(None),
                                VideoFormation.date_expiration < aujourd_hui) \
                        .update({"active": False}, synchronize_session=False)

    # 3) CV des etudiants expires apres 9 mois : on retire le CV, on garde le compte
    for et in Etudiant.query.filter(Etudiant.cv_url.isnot(None),
                                    Etudiant.date_expiration_cv.isnot(None),
                                    Etudiant.date_expiration_cv < aujourd_hui).all():
        supprimer_fichier_distant(et.cv_url)
        et.cv_url = None
        if et.user:
            db.session.add(Message(user_id=et.user.id,
                                   contenu="Votre CV a expire, merci de redéposer un nouveau CV."))

    # 4) entreprises sans registre : rappels J-30, J-7, J-1 puis suspension a J+0
    for e in Entreprise.query.filter_by(statut="valide_sans_registre").all():
        if not e.date_limite_registre:
            continue
        jours_restants = (e.date_limite_registre - aujourd_hui).days
        if jours_restants <= 0:
            e.statut = "suspendu_registre"
            if e.user:
                e.user.actif = False
                db.session.add(Message(user_id=e.user.id,
                    contenu="Le delai de 4 mois est depasse. Votre compte est desactive "
                            "jusqu'a l'envoi de votre registre de commerce."))
            Offre.query.filter_by(entreprise_id=e.id) \
                      .update({"active": False}, synchronize_session=False)
        elif jours_restants in (30, 7, 1) and e.dernier_rappel != str(jours_restants) and e.user:
            db.session.add(Message(user_id=e.user.id,
                contenu=f"Il vous reste {jours_restants} jours pour envoyer votre registre de commerce."))
            e.dernier_rappel = str(jours_restants)

    db.session.commit()


def supprimer_fichier_distant(url_fichier):
    """Supprime un fichier de Cloudinary (ou du dossier local en dev)."""
    if not url_fichier:
        return
    try:
        if url_fichier.startswith("http"):
            if "cloudinary" in url_fichier and cfg.CLOUDINARY_URL:
                chemin = urlparse(url_fichier).path            # /<cloud>/raw/upload/bensa/cvs/xxx
                parties = chemin.split("/upload/", 1)
                if len(parties) == 2:
                    resource_type = "video" if "/video/upload/" in chemin else "raw"
                    cloudinary.uploader.destroy(parties[1].rsplit(".", 1)[0],
                                                resource_type=resource_type)
        else:
            chemin_local = os.path.abspath(url_fichier)
            if chemin_local.startswith(UPLOAD_FOLDER) and os.path.exists(chemin_local):
                os.remove(chemin_local)
    except Exception as e:
        print(f"[FICHIER - suppression] {e}")


# ----------------------------------------------------------------------
# Donnees de reference (10 grandes entreprises agricoles du Benin)
# ----------------------------------------------------------------------
ENTREPRISES_REFERENCE = [
    ("Centre Songhaï", "Formation & production agricole durable", "Route de Ouando, 01 BP 597 Porto-Novo", 6.5956, 2.6211),
    ("Benin Agri Business SA", "Agro-industrie (soja, huile, manioc)", "Zone industrielle Glo-Djigbe (GDIZ), Abomey-Calavi", 6.4490, 2.0926),
    ("Fludor Benin SA", "Transformation oleagineuse (coton, soja)", "03 BP 4304 Cotonou", 6.3703, 2.3912),
    ("Agritech Benin", "Agroalimentaire & intrants", "01 BP 7470 Cotonou, Ilot 92, Quartier Finangnon", 6.3520, 2.4216),
    ("Afruitex", "Ananas et fruits exotiques", "06 BP 2470 Cotonou, Lot 138B, Quartier Camp Guézo", 6.3600, 2.4400),
    ("Sagrico", "Distribution intrants & materiel agricole", "03 BP 0530 Cotonou", 6.3560, 2.4120),
    ("CDPA Sarl", "Developpement de la pomme de terre & semences", "08 BP 665, Carre 516, Quartier Gbena, Cotonou", 6.3390, 2.4310),
    ("Agrobio Benin", "Agriculture biologique", "Cotonou, Ilot 42-41, Quartier Patte d'Oie", 6.3660, 2.4290),
    ("Fan Milk SA", "Produits laitiers & agroalimentaire", "04 BP 1049 Akpakpa, Cotonou", 6.3710, 2.4420),
    ("Miellerie La Ruche Benie", "Apiculture & miels du Benin", "Togoudo, Abomey-Calavi", 6.4650, 2.3200),
]


def seed_reference():
    with app.app_context():
        if Entreprise.query.filter_by(est_reference=True).count() >= 10:
            return
        for nom, secteur, adresse, lat, lng in ENTREPRISES_REFERENCE:
            if Entreprise.query.filter_by(nom=nom).first():
                continue
            e = Entreprise(nom=nom, secteur=secteur, adresse=adresse, pays="Bénin",
                           latitude=lat, longitude=lng, statut="valide", est_reference=True)
            db.session.add(e)
            db.session.flush()
            db.session.add(Offre(
                entreprise_id=e.id,
                titre=f"Offre d'exemple - {nom} : stage / emploi en agronomie",
                type_offre="stage",
                description=(f"{nom} ({adresse}) accueille des stagiaires et recrute des profils "
                             "en agronomie. Cette annonce d'exemple illustre la vitrine de la page "
                             "d'accueil. L'entreprise officielle peut revendiquer ce profil en "
                             "s'inscrivant gratuitement."),
                pays="Bénin", documents_requis="cv,lettre_motivation",
                date_publication=date.today(),
                date_expiration=ajouter_mois(date.today(), cfg.DUREE_OFFRE_MOIS)))
        db.session.commit()


def seed_admin():
    with app.app_context():
        if not User.query.filter_by(role="admin").first():
            db.session.add(User(email=cfg.ADMIN_EMAIL, role="admin", actif=True,
                                password_hash=hasher_mot_de_passe(cfg.ADMIN_PASSWORD)))
            db.session.commit()


def journaliser(action):
    db.session.add(JournalAdmin(action=action))
    db.session.commit()


# ----------------------------------------------------------------------
# Uploads (Cloudinary si configure, sinon /static/uploads en dev)
# ----------------------------------------------------------------------
def uploader_fichier(fichier, dossier, kind="doc", max_bytes=None):
    """kind = 'doc' (PDF/image via resource_type raw) ou 'video' (resource_type video)."""
    max_bytes = max_bytes or cfg.MAX_DOC_BYTES
    if not fichier or not fichier.filename:
        return None, "Aucun fichier fourni."
    contenu = fichier.read()
    if not fichier_valide(fichier.filename, len(contenu), kind, max_bytes):
        return None, "Fichier refuse (type non autorise ou taille trop grande)."
    resource_type = "video" if kind == "video" else "raw"
    if cfg.CLOUDINARY_URL:
        res = cloudinary.uploader.upload(io.BytesIO(contenu),
                                         resource_type=resource_type,
                                         folder=f"bensa/{dossier}")
        return res["secure_url"], None
    os.makedirs(f"static/uploads/{dossier}", exist_ok=True)
    import uuid
    nom = f"{uuid.uuid4().hex}_{os.path.basename(fichier.filename)}"
    with open(f"static/uploads/{dossier}/{nom}", "wb") as f:
        f.write(contenu)
    return f"static/uploads/{dossier}/{nom}", None


def utilisateur_courant():
    uid = session.get("uid")
    return User.query.get(uid) if uid else None


def requiert_role(role):
    u = utilisateur_courant()
    if not u or u.role != role or not u.actif:
        abort(403)
    return u


# ----------------------------------------------------------------------
# Page d'accueil animee (affichee avant la page d'accueil)
# ----------------------------------------------------------------------
@app.route("/")
def bienvenue():
    if session.get("bienvenue_vue"):
        return redirect(url_for("accueil"))
    session["bienvenue_vue"] = True
    return render_template("bienvenue.html")


# ----------------------------------------------------------------------
# Pages publiques
# ----------------------------------------------------------------------
@app.route("/accueil")
def accueil():
    nettoyer_expires()
    publications = Offre.query.filter_by(publiee_par_admin=True, active=True) \
                              .order_by(Offre.created_at.desc()).limit(6).all()
    entreprises = Entreprise.query.filter_by(est_reference=True) \
                                  .order_by(Entreprise.nom).all()
    return render_template("accueil.html", publications=publications,
                           entreprises=entreprises, user=utilisateur_courant())


@app.route("/choisir-pays")
def choisir_pays():
    return render_template("inscription_choix.html", pays=PAYS)


@app.route("/choix-profil/<pays>")
def choix_profil(pays):
    if pays not in PAYS:
        abort(404)
    return render_template("choix_profil.html", pays=pays)


@app.route("/inscription/<pays>/etudiant", methods=["GET", "POST"])
def inscription_etudiant(pays):
    if pays not in PAYS:
        abort(404)
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        mdp = request.form.get("password", "")
        if not request.form.get("consentement"):
            flash("Vous devez accepter les Conditions Generales d'Utilisation et la "
                  "Politique de confidentialite pour vous inscrire.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("Un compte existe deja avec cet e-mail.", "danger")
        elif len(mdp) < 8:
            flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
        else:
            u = User(email=email, password_hash=hasher_mot_de_passe(mdp),
                     role="etudiant", pays=pays)
            db.session.add(u)
            db.session.flush()
            db.session.add(Etudiant(
                user_id=u.id, prenom=request.form.get("prenom", "").strip(),
                nom=request.form.get("nom", "").strip(),
                telephone=request.form.get("telephone", "").strip(),
                ecole=request.form.get("ecole", "").strip(),
                filiere=request.form.get("filiere", "").strip(),
                niveau_etudes=request.form.get("niveau_etudes", "Licence 3"),
                ville=request.form.get("ville", "").strip()))
            db.session.commit()
            envoyer_mail(email, "Bienvenue sur BENSA",
                         "Votre compte etudiant a ete cree, en attente de validation.")
            flash("Votre compte a ete cree, en attente de validation.", "success")
            return redirect(url_for("connexion"))
    return render_template("inscription_etudiant.html", pays=pays, niveaux=NIVEAUX)


@app.route("/inscription/<pays>/entreprise", methods=["GET"])
@app.route("/inscription/<pays>/entreprise/<mode>", methods=["GET", "POST"])
def inscription_entreprise(pays, mode=None):
    if pays not in PAYS or (mode and mode not in ("avec-registre", "sans-registre")):
        abort(404)
    if not mode:
        return render_template("inscription_entreprise_choix.html", pays=pays)
    avec_registre = mode == "avec-registre"
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        mdp = request.form.get("password", "")
        if not request.form.get("consentement"):
            flash("Vous devez accepter les Conditions Generales d'Utilisation et la "
                  "Politique de confidentialite pour vous inscrire.", "danger")
            return render_template("inscription_entreprise.html", pays=pays,
                                   avec_registre=avec_registre)
        if User.query.filter_by(email=email).first():
            flash("Un compte existe deja avec cet e-mail.", "danger")
            return render_template("inscription_entreprise.html", pays=pays,
                                   avec_registre=avec_registre)
        registre_url, rcm = None, None
        if avec_registre:
            registre_url, erreur = uploader_fichier(request.files.get("registre"), "registres")
            if erreur:
                flash(erreur, "danger")
                return render_template("inscription_entreprise.html", pays=pays,
                                       avec_registre=True)
            rcm = request.form.get("rcm_numero", "").strip()
        elif len(mdp) < 8:
            flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
            return render_template("inscription_entreprise.html", pays=pays,
                                   avec_registre=False)
        aujourd_hui = date.today()
        u = User(email=email, password_hash=hasher_mot_de_passe(mdp),
                 role="entreprise", pays=pays)
        db.session.add(u)
        db.session.flush()
        try:
            lat = float(request.form.get("latitude") or 0) or None
            lng = float(request.form.get("longitude") or 0) or None
        except ValueError:
            lat = lng = None
        db.session.add(Entreprise(
            user_id=u.id, nom=request.form.get("nom", "").strip(),
            responsable=request.form.get("responsable", "").strip(),
            secteur=request.form.get("secteur", "").strip(),
            rcm_numero=rcm, registre_url=registre_url,
            statut="en_attente" if avec_registre else "en_attente_sans_registre",
            pays=pays, ville=request.form.get("ville", "").strip(),
            adresse=request.form.get("adresse", "").strip(),
            latitude=lat, longitude=lng,
            telephone=request.form.get("telephone", "").strip(),
            description=request.form.get("description", "").strip(),
            date_inscription=aujourd_hui,
            date_limite_registre=None if avec_registre else ajouter_mois(aujourd_hui, cfg.DELAI_REGISTRE_MOIS)))
        db.session.commit()
        flash("Votre inscription a ete enregistree, en attente de validation.", "success")
        return redirect(url_for("connexion"))
    return render_template("inscription_entreprise.html", pays=pays,
                           avec_registre=avec_registre)


@app.route("/connexion", methods=["GET", "POST"])
def connexion():
    if request.method == "POST":
        ip = ip_client()
        if not login_autorise(ip):
            flash("Trop de tentatives. Reessayez dans 5 minutes.", "danger")
            return render_template("connexion.html")
        email = request.form.get("email", "").strip().lower()
        mot_de_passe = request.form.get("password", "")
        u = User.query.filter_by(email=email).first()
        if u and verifier_mot_de_passe(mot_de_passe, u.password_hash):
            # Une entreprise suspendue pour registre peut se connecter uniquement
            # pour regulariser sa situation (envoyer le registre).
            if not u.actif:
                e = u.entreprise if u.role == "entreprise" else None
                if not (e and e.statut == "suspendu_registre"):
                    flash("Ce compte est desactive. Contactez l'administration.", "danger")
                    return render_template("connexion.html")
            session["uid"] = u.id
            session.permanent = True
            if u.role == "admin":
                return redirect(url_for("admin"))
            if u.role == "entreprise":
                return redirect(url_for("tableau_bord_entreprise"))
            return redirect(url_for("espace_etudiant"))
        else:
            enregistrer_echec(ip)
            flash("E-mail ou mot de passe incorrect.", "danger")
    return render_template("connexion.html")


@app.route("/deconnexion")
def deconnexion():
    session.clear()
    return redirect(url_for("bienvenue"))


# ----------------------------------------------------------------------
# Pages legales (loi n 2017-20, Code du numerique du Benin)
# ----------------------------------------------------------------------
@app.route("/mentions-legales")
def mentions_legales():
    return render_template("mentions_legales.html")


@app.route("/cgu")
def cgu():
    return render_template("cgu.html")


@app.route("/confidentialite")
def confidentialite():
    return render_template("confidentialite.html")


# ----------------------------------------------------------------------
# Formations & bourses (public)
# ----------------------------------------------------------------------
@app.route("/formations")
def formations():
    nettoyer_expires()
    videos = VideoFormation.query.filter_by(active=True) \
                                  .order_by(VideoFormation.created_at.desc()).all()
    bourses = Offre.query.filter(Offre.type_offre.in_(["formation", "bourse"]),
                                 Offre.publiee_par_admin.is_(True),
                                 Offre.active.is_(True)).all()
    return render_template("formations.html", videos=videos, bourses=bourses,
                           user=utilisateur_courant())


# ----------------------------------------------------------------------
# Espace entreprise
# ----------------------------------------------------------------------
@app.route("/tableau-bord-entreprise")
def tableau_bord_entreprise():
    u = requiert_role("entreprise")
    e = u.entreprise
    offres = Offre.query.filter_by(entreprise_id=e.id) \
                        .order_by(Offre.created_at.desc()).all()
    candidatures = (Candidature.query.join(Offre)
                               .filter(Offre.entreprise_id == e.id)
                               .order_by(Candidature.created_at.desc()).all())
    jours_registre = None
    if e.date_limite_registre:
        jours_registre = (e.date_limite_registre - date.today()).days
    messages = Message.query.filter_by(user_id=u.id) \
                            .order_by(Message.created_at.desc()).limit(10).all()
    return render_template("tableau_bord_entreprise.html", e=e, offres=offres,
                           candidatures=candidatures, docs=DOCS_POSSIBLES,
                           jours_registre=jours_registre, messages=messages)


@app.route("/publier-offre", methods=["POST"])
def publier_offre():
    u = requiert_role("entreprise")
    e = u.entreprise
    if e.statut not in PUBLIABLE:
        flash("Vous ne pouvez pas publier tant que votre compte n'est pas valide "
              "ou regularise.", "danger")
        return redirect(url_for("tableau_bord_entreprise"))
    docs = request.form.getlist("documents_requis") or ["cv"]
    aujourd_hui = date.today()
    db.session.add(Offre(
        entreprise_id=e.id,
        titre=request.form.get("titre", "").strip(),
        type_offre=request.form.get("type_offre", "emploi"),
        description=request.form.get("description", "").strip(),
        pays=e.user.pays or "Bénin", ville=e.ville,
        documents_requis=",".join(docs),
        date_publication=aujourd_hui, date_expiration=ajouter_mois(aujourd_hui, cfg.DUREE_OFFRE_MOIS),
        date_limite=datetime.strptime(request.form["date_limite"], "%Y-%m-%d").date()
        if request.form.get("date_limite") else None))
    db.session.commit()
    flash("Offre publiee. Elle restera visible pendant 3 mois.", "success")
    return redirect(url_for("tableau_bord_entreprise"))


@app.route("/offre/<int:oid>/prolonger", methods=["POST"])
def prolonger_offre(oid):
    u = requiert_role("entreprise")
    o = Offre.query.get_or_404(oid)
    if o.entreprise_id != u.entreprise.id:
        abort(403)
    o.active = True
    o.date_publication = date.today()
    o.date_expiration = ajouter_mois(date.today(), cfg.DUREE_OFFRE_MOIS)
    db.session.commit()
    flash("Offre republiee pour 3 mois.", "success")
    return redirect(url_for("tableau_bord_entreprise"))


@app.route("/envoyer-registre", methods=["POST"])
def envoyer_registre():
    """Regularisation : une entreprise sans registre (ou suspendue pour ce motif)
    envoie son registre, puis repasse en attente de validation."""
    u = requiert_role("entreprise")
    e = u.entreprise
    url, erreur = uploader_fichier(request.files.get("registre"), "registres")
    if erreur:
        flash(erreur, "danger")
    else:
        e.registre_url = url
        e.rcm_numero = request.form.get("rcm_numero", "").strip() or e.rcm_numero
        e.statut = "en_attente"
        e.dernier_rappel = None
        u.actif = True
        db.session.commit()
        journaliser(f"Registre envoye pour regularisation : {e.nom}")
        flash("Registre recu. Votre compte attend la validation de l'administration.",
              "success")
    return redirect(url_for("tableau_bord_entreprise"))


@app.route("/cv-banque")
def cv_banque():
    u = requiert_role("entreprise")
    if u.entreprise.statut not in PUBLIABLE:
        flash("L'acces aux CV est reserve aux entreprises validees par "
              "l'administration.", "warning")
        return redirect(url_for("tableau_bord_entreprise"))
    niveau = request.args.get("niveau", "")
    q = Etudiant.query.filter(Etudiant.cv_url.isnot(None))
    if niveau:
        q = q.filter_by(niveau_etudes=niveau)
    return render_template("liste_cv.html", etudiants=q.all(), niveaux=NIVEAUX,
                           niveau=niveau)


@app.route("/candidature/<int:cid>/statut/<statut>", methods=["POST"])
def changer_statut(cid, statut):
    u = requiert_role("entreprise")
    c = Candidature.query.get_or_404(cid)
    if c.offre.entreprise_id != u.entreprise.id or statut not in ("vue", "acceptee", "rejetee"):
        abort(403)
    c.statut = statut
    db.session.commit()
    return redirect(request.referrer or url_for("tableau_bord_entreprise"))


# ----------------------------------------------------------------------
# Espace etudiant (offres des entreprises reservees aux inscrits)
# ----------------------------------------------------------------------
@app.route("/espace-etudiant")
def espace_etudiant():
    u = requiert_role("etudiant")
    nettoyer_expires()
    offres = Offre.query.filter(Offre.entreprise_id.isnot(None), Offre.active.is_(True),
                                Offre.entreprise.has(Entreprise.statut.in_(PUBLIABLE))) \
                        .order_by(Offre.created_at.desc()).all()
    mes = {c.offre_id for c in Candidature.query.filter_by(etudiant_id=u.etudiant.id)}
    cv_expire = (u.etudiant.cv_url is None and
                 u.etudiant.date_expiration_cv is not None and
                 u.etudiant.date_expiration_cv < date.today())
    return render_template("espace_etudiant.html", offres=offres, mes=mes, user=u,
                           cv_expire=cv_expire)


@app.route("/offre/<int:oid>", methods=["GET", "POST"])
def detail_offre(oid):
    offre = Offre.query.get_or_404(oid)
    u = utilisateur_courant()
    # Les offres d'entreprise ne sont visibles que par les etudiants inscrits ;
    # les publications de l'administration (bourses, formations, offres) sont publiques.
    if offre.entreprise_id:
        if not offre.active or offre.entreprise.statut not in PUBLIABLE:
            abort(404)
        if not u or u.role != "etudiant":
            flash("Connectez-vous avec un compte etudiant pour voir cette offre.",
                  "warning")
            return redirect(url_for("connexion"))
    if request.method == "POST":
        if not u or u.role != "etudiant":
            return redirect(url_for("connexion"))
        if offre.id in {c.offre_id for c in Candidature.query.filter_by(etudiant_id=u.etudiant.id)}:
            flash("Vous avez deja candidate a cette offre.", "info")
            return redirect(url_for("espace_etudiant"))
        cv_url = lettre_url = None
        if "cv" in offre.docs_liste:
            cv_url, err = uploader_fichier(request.files.get("cv_file"), "cvs")
            if err:
                flash(err, "danger")
                return render_template("detail_offre.html", offre=offre, user=u)
        if "lettre_motivation" in offre.docs_liste:
            lettre_url, err = uploader_fichier(request.files.get("lettre_file"), "lettres")
            if err:
                flash(err, "danger")
                return render_template("detail_offre.html", offre=offre, user=u)
        db.session.add(Candidature(offre_id=offre.id, etudiant_id=u.etudiant.id,
                                   cv_url=cv_url or u.etudiant.cv_url,
                                   lettre_url=lettre_url,
                                   message=request.form.get("message", "")))
        db.session.commit()
        flash("Candidature envoyee.", "success")
        return redirect(url_for("espace_etudiant"))
    return render_template("detail_offre.html", offre=offre, user=u)


@app.route("/depot-cv", methods=["POST"])
def depot_cv():
    u = requiert_role("etudiant")
    url, err = uploader_fichier(request.files.get("cv"), "cvs")
    if err:
        flash(err, "danger")
    else:
        if u.etudiant.cv_url:
            supprimer_fichier_distant(u.etudiant.cv_url)
        u.etudiant.cv_url = url
        u.etudiant.date_depot_cv = date.today()
        u.etudiant.date_expiration_cv = ajouter_mois(date.today(), cfg.DUREE_CV_MOIS)
        db.session.commit()
        flash("CV depose. Il restera visible pendant 9 mois.", "success")
    return redirect(url_for("espace_etudiant"))


# ----------------------------------------------------------------------
# Suppression de compte (anonymisation, conformite loi 2017-20)
# ----------------------------------------------------------------------
@app.route("/supprimer-compte", methods=["POST"])
def supprimer_compte():
    u = utilisateur_courant()
    if not u:
        return redirect(url_for("connexion"))
    if u.role == "admin":
        flash("Le compte administrateur ne peut pas etre supprime ici.", "danger")
        return redirect(request.referrer or url_for("accueil"))
    # Anonymisation : on garde les traces utiles, on supprime les donnees personnelles
    if u.etudiant and u.etudiant.cv_url:
        supprimer_fichier_distant(u.etudiant.cv_url)
        u.etudiant.cv_url = None
    if u.entreprise and u.entreprise.registre_url:
        supprimer_fichier_distant(u.entreprise.registre_url)
        u.entreprise.registre_url = None
    email_anonyme = f"anonyme_{u.id}@supprime.bensa"
    u.email = email_anonyme
    u.password_hash = "compte-supprime"
    u.actif = False
    u.pays = None
    if u.etudiant:
        u.etudiant.prenom = "Compte"
        u.etudiant.nom = f"supprime #{u.id}"
        u.etudiant.telephone = None
        u.etudiant.ecole = None
        u.etudiant.filiere = None
        u.etudiant.ville = None
        u.etudiant.photo_url = None
    if u.entreprise:
        u.entreprise.nom = f"Entreprise supprimee #{u.id}"
        u.entreprise.responsable = None
        u.entreprise.telephone = None
        u.entreprise.adresse = None
        u.entreprise.description = None
        u.entreprise.statut = "suspendu"
        Offre.query.filter_by(entreprise_id=u.entreprise.id) \
                   .update({"active": False}, synchronize_session=False)
    db.session.commit()
    journaliser(f"Compte anonymise : role {u.role}")
    session.clear()
    flash("Votre compte a ete supprime et vos donnees personnelles anonymisees.",
          "info")
    return redirect(url_for("bienvenue"))


# ----------------------------------------------------------------------
# Carte de geolocalisation + recherche
# ----------------------------------------------------------------------
@app.route("/carte")
def carte():
    return render_template("carte.html", pays=PAYS, user=utilisateur_courant())


@app.route("/api/recherche")
def api_recherche():
    q = (request.args.get("q") or "").strip()
    pays = (request.args.get("pays") or "").strip()
    ville = (request.args.get("ville") or "").strip()

    req = Entreprise.query.outerjoin(User, Entreprise.user_id == User.id) \
                          .filter(Entreprise.statut.in_(PUBLIABLE))
    if pays:    # filtre PAYS : uniquement sur les champs pays
        req = req.filter(or_(Entreprise.pays == pays, User.pays == pays))
    if ville:   # filtre VILLE : uniquement sur le champ ville
        req = req.filter(Entreprise.ville.ilike(f"%{ville}%"))
    if q:
        motif = f"%{q}%"
        req = req.filter(or_(Entreprise.nom.ilike(motif), Entreprise.secteur.ilike(motif),
                             Entreprise.adresse.ilike(motif)))
    entreprises = [{"nom": e.nom, "secteur": e.secteur, "adresse": e.adresse,
                    "lat": e.latitude, "lng": e.longitude}
                   for e in req.limit(50).all()]

    req_o = Offre.query.filter(Offre.active.is_(True))
    if pays:
        req_o = req_o.filter(Offre.pays == pays)
    if q:
        req_o = req_o.filter(or_(Offre.titre.ilike(f"%{q}%"),
                                 Offre.description.ilike(f"%{q}%")))
    offres = [{"titre": o.titre, "type": o.type_offre, "ville": o.ville,
              "url": url_for("detail_offre", oid=o.id)} for o in req_o.limit(20).all()]
    return jsonify(entreprises=entreprises, offres=offres)


# ----------------------------------------------------------------------
# Administration (createur de la plateforme uniquement)
# ----------------------------------------------------------------------
@app.route("/admin")
def admin():
    requiert_role("admin")
    entreprises = Entreprise.query.filter(Entreprise.est_reference.is_(False)) \
                                   .order_by(Entreprise.id.desc()).all()
    offres = Offre.query.filter_by(publiee_par_admin=True) \
                        .order_by(Offre.created_at.desc()).all()
    videos = VideoFormation.query.order_by(VideoFormation.created_at.desc()).all()
    etudiants = Etudiant.query.count()
    return render_template("admin.html", entreprises=entreprises, offres=offres,
                           videos=videos, etudiants=etudiants,
                           maintenant=date.today())


@app.route("/admin/entreprise/<int:eid>/<action>", methods=["POST"])
def admin_entreprise(eid, action):
    requiert_role("admin")
    e = Entreprise.query.get_or_404(eid)
    if action in ("valider", "activer"):
        # une entreprise qui n'a pas encore de registre reste sous le regime 4 mois
        if e.registre_url:
            e.statut = "valide"
        else:
            e.statut = "valide_sans_registre"
            if not e.date_limite_registre:
                e.date_limite_registre = ajouter_mois(date.today(), cfg.DELAI_REGISTRE_MOIS)
        e.user.actif = True
        message = f"Entreprise validee : {e.nom}"
    elif action == "rejeter":
        e.statut = "rejete"
        e.user.actif = False
        message = f"Entreprise rejetee (registre non conforme) : {e.nom}"
    elif action == "desactiver":
        e.statut = "suspendu"
        e.user.actif = False
        message = f"Entreprise desactivee : {e.nom}"
    else:
        abort(400)
    db.session.commit()
    journaliser(message)
    flash(message, "info")
    return redirect(url_for("admin"))


@app.route("/admin/publier", methods=["POST"])
def admin_publier():
    u = requiert_role("admin")
    docs = request.form.getlist("documents_requis") or ["cv"]
    aujourd_hui = date.today()
    db.session.add(Offre(entreprise_id=None, publiee_par_admin=True,
                         titre=request.form.get("titre", "").strip(),
                         type_offre=request.form.get("type_offre", "emploi"),
                         description=request.form.get("description", "").strip(),
                         pays=request.form.get("pays", "Bénin"),
                         ville=request.form.get("ville", "").strip(),
                         documents_requis=",".join(docs),
                         date_publication=aujourd_hui,
                         date_expiration=ajouter_mois(aujourd_hui, cfg.DUREE_OFFRE_MOIS)))
    db.session.commit()
    journaliser(f"Publication admin par {u.email}")
    flash("Publication ajoutee. Visible par tous pendant 3 mois.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/video", methods=["POST"])
def admin_video():
    requiert_role("admin")
    f = request.files.get("video")
    if not f or not f.filename:
        flash("Aucune video fournie.", "danger")
        return redirect(url_for("admin"))
    url, erreur = uploader_fichier(f, "videos", kind="video",
                                   max_bytes=cfg.MAX_VIDEO_BYTES)
    if erreur:
        flash(erreur, "danger")
        return redirect(url_for("admin"))
    aujourd_hui = date.today()
    db.session.add(VideoFormation(titre=request.form.get("titre", "Formation"),
                                  description=request.form.get("description", ""),
                                  video_url=url, mimetype=f.mimetype or "video/mp4",
                                  taille=f.content_length or 0,
                                  date_publication=aujourd_hui,
                                  date_expiration=ajouter_mois(aujourd_hui, cfg.DUREE_OFFRE_MOIS)))
    db.session.commit()
    journaliser(f"Video de formation ajoutee : {request.form.get('titre', '')}")
    flash("Video de formation publiee. Visible pendant 3 mois.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/offre/<int:oid>/supprimer", methods=["POST"])
def admin_supprimer_offre(oid):
    requiert_role("admin")
    o = Offre.query.get_or_404(oid)
    o.active = False
    db.session.commit()
    journaliser(f"Offre archivee : {o.titre}")
    return redirect(url_for("admin"))


@app.route("/admin/registre/<int:eid>")
def admin_registre(eid):
    requiert_role("admin")
    e = Entreprise.query.get_or_404(eid)
    if not e.registre_url:
        abort(404)
    if e.registre_url.startswith("http"):
        return redirect(e.registre_url)
    # Securite : on ne sert jamais un chemin brut venant de la base.
    chemin = os.path.realpath(e.registre_url)
    if not chemin.startswith(UPLOAD_FOLDER + os.sep):
        abort(403)
    return send_file(chemin)


# ----------------------------------------------------------------------
# Gestion des erreurs
# ----------------------------------------------------------------------
@app.errorhandler(403)
def erreur403(e):
    return render_template("erreur.html", code=403, message="Acces refuse."), 403


@app.errorhandler(404)
def erreur404(e):
    return render_template("erreur.html", code=404, message="Page introuvable."), 404


@app.errorhandler(413)
def erreur413(e):
    flash("Fichier trop volumineux : 8 Mo maximum pour une video, 16 Mo au total "
          "par envoi. Veuillez reduire la taille du fichier.", "danger")
    return redirect(request.referrer or url_for("accueil"))


# ----------------------------------------------------------------------
# Demarrage
# ----------------------------------------------------------------------
migrer_base()
nettoyer_expires()
seed_admin()
seed_reference()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
