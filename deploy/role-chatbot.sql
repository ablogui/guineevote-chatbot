-- Rôle PostgreSQL du service Python du chatbot, dans la base de GuinéeVote.
-- Écriture dans son seul schéma `chatbot` ; lecture seule des tables de contenus de Laravel.
-- Usage (sur le serveur) :
--   sudo -u postgres psql -d <base> -v mdp="'<mot de passe>'" -f role-chatbot.sql
-- Rejouable : le mot de passe est remis à chaque passage, les droits sont ajoutés s'ils manquent.

\set ON_ERROR_STOP on

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chatbot') THEN
        CREATE ROLE chatbot LOGIN;
    END IF;
END $$;
ALTER ROLE chatbot WITH LOGIN PASSWORD :mdp NOSUPERUSER NOCREATEDB NOCREATEROLE;

-- Extensions déjà présentes en principe (ancien moteur) ; le service les crée sinon, mais n'en a pas le droit
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE SCHEMA IF NOT EXISTS chatbot AUTHORIZATION chatbot;

GRANT CONNECT ON DATABASE :"DBNAME" TO chatbot;
GRANT USAGE ON SCHEMA public TO chatbot;
GRANT SELECT ON faqs, faq_categories, proposals, themes, candidate_proposals, fact_checks, verdicts,
      articles, documents, text_contents, candidate_documents, election_updates, electoral_cartography TO chatbot;

-- Tables qui contiennent des coordonnées (candidats, observateurs, témoins) : seulement les colonnes lues par
-- ia-service/app/sources.py et app/structure.py
GRANT SELECT (id, full_name, slug, party_name, party_acronym, profession, birth_date, short_bio, full_bio,
              party_presentation, education, experience, is_published, display_order) ON candidates TO chatbot;
GRANT SELECT (id, region, prefecture, sous_prefecture, localite, centre_vote, zone, bureau_vote_number,
              nb_electeurs_inscrits, nb_electeurs_votants, evaluation, conformity_score, issues_detected,
              report_timestamp, status, deleted_at) ON bureau_vote_reports TO chatbot;
GRANT SELECT (id, title, category, location, region, prefecture, commune, occurred_at, public_description, status,
              is_public, published_at, deleted_at) ON incidents TO chatbot;

-- Rien d'autre : pas d'accès aux utilisateurs, sessions, conversations WhatsApp, soumissions, etc.
