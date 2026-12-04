"""Nome suggerito per un disegno guardando l'IMMAGINE (SigLIP 2 "zero-shot", lo stesso modello della ricerca per
significato): l'impronta della miniatura contro la descrizione di qualche centinaio di soggetti comuni nei ricami.
Dà il soggetto principale («Volpe», «Pupazzo di neve»), non una descrizione: per i nomi che non dicono niente
(«Immagine ChatGPT 1 dic 2026, 15_21_46», «IMG_1234», «Senza titolo») è già un bel passo avanti.

Le impronte del vocabolario si calcolano una volta sola e restano in _catalogo/nomi_vocab.npy.
"""
import os
import re

import numpy as np

# (inglese per SigLIP, italiano, spagnolo, francese)
VOCAB = [
    ("fox", "Volpe", "Zorro", "Renard"), ("cat", "Gatto", "Gato", "Chat"), ("kitten", "Gattino", "Gatito", "Chaton"),
    ("dog", "Cane", "Perro", "Chien"), ("puppy", "Cagnolino", "Cachorro", "Chiot"), ("wolf", "Lupo", "Lobo", "Loup"),
    ("bear", "Orso", "Oso", "Ours"), ("teddy bear", "Orsetto", "Osito de peluche", "Nounours"),
    ("panda", "Panda", "Panda", "Panda"), ("koala", "Koala", "Koala", "Koala"), ("lion", "Leone", "León", "Lion"),
    ("tiger", "Tigre", "Tigre", "Tigre"), ("elephant", "Elefante", "Elefante", "Éléphant"),
    ("giraffe", "Giraffa", "Jirafa", "Girafe"), ("zebra", "Zebra", "Cebra", "Zèbre"),
    ("monkey", "Scimmia", "Mono", "Singe"), ("rabbit", "Coniglio", "Conejo", "Lapin"),
    ("bunny", "Coniglietto", "Conejito", "Lapinou"), ("squirrel", "Scoiattolo", "Ardilla", "Écureuil"),
    ("hedgehog", "Riccio", "Erizo", "Hérisson"), ("mouse", "Topolino", "Ratón", "Souris"),
    ("deer", "Cervo", "Ciervo", "Cerf"), ("reindeer", "Renna", "Reno", "Renne"), ("horse", "Cavallo", "Caballo", "Cheval"),
    ("unicorn", "Unicorno", "Unicornio", "Licorne"), ("cow", "Mucca", "Vaca", "Vache"), ("pig", "Maialino", "Cerdito", "Cochon"),
    ("sheep", "Pecora", "Oveja", "Mouton"), ("lamb", "Agnellino", "Corderito", "Agneau"), ("goat", "Capra", "Cabra", "Chèvre"),
    ("donkey", "Asinello", "Burro", "Âne"), ("chicken", "Gallina", "Gallina", "Poule"), ("rooster", "Gallo", "Gallo", "Coq"),
    ("chick", "Pulcino", "Pollito", "Poussin"), ("duck", "Papera", "Pato", "Canard"), ("swan", "Cigno", "Cisne", "Cygne"),
    ("owl", "Gufo", "Búho", "Hibou"), ("eagle", "Aquila", "Águila", "Aigle"), ("parrot", "Pappagallo", "Loro", "Perroquet"),
    ("flamingo", "Fenicottero", "Flamenco", "Flamant rose"), ("penguin", "Pinguino", "Pingüino", "Pingouin"),
    ("bird", "Uccellino", "Pajarito", "Oiseau"), ("robin", "Pettirosso", "Petirrojo", "Rouge-gorge"),
    ("hummingbird", "Colibrì", "Colibrí", "Colibri"), ("peacock", "Pavone", "Pavo real", "Paon"),
    ("butterfly", "Farfalla", "Mariposa", "Papillon"), ("bee", "Ape", "Abeja", "Abeille"),
    ("ladybug", "Coccinella", "Mariquita", "Coccinelle"), ("dragonfly", "Libellula", "Libélula", "Libellule"),
    ("snail", "Lumaca", "Caracol", "Escargot"), ("frog", "Rana", "Rana", "Grenouille"), ("turtle", "Tartaruga", "Tortuga", "Tortue"),
    ("snake", "Serpente", "Serpiente", "Serpent"), ("lizard", "Lucertola", "Lagarto", "Lézard"),
    ("dinosaur", "Dinosauro", "Dinosaurio", "Dinosaure"), ("dragon", "Drago", "Dragón", "Dragon"),
    ("fish", "Pesce", "Pez", "Poisson"), ("whale", "Balena", "Ballena", "Baleine"), ("dolphin", "Delfino", "Delfín", "Dauphin"),
    ("shark", "Squalo", "Tiburón", "Requin"), ("octopus", "Polpo", "Pulpo", "Pieuvre"), ("crab", "Granchio", "Cangrejo", "Crabe"),
    ("seahorse", "Cavalluccio marino", "Caballito de mar", "Hippocampe"), ("starfish", "Stella marina", "Estrella de mar", "Étoile de mer"),
    ("shell", "Conchiglia", "Concha", "Coquillage"), ("mermaid", "Sirena", "Sirena", "Sirène"),
    ("fairy", "Fatina", "Hada", "Fée"), ("princess", "Principessa", "Princesa", "Princesse"), ("angel", "Angelo", "Ángel", "Ange"),
    ("witch", "Strega", "Bruja", "Sorcière"), ("ghost", "Fantasma", "Fantasma", "Fantôme"), ("skull", "Teschio", "Calavera", "Tête de mort"),
    ("pumpkin", "Zucca", "Calabaza", "Citrouille"), ("bat", "Pipistrello", "Murciélago", "Chauve-souris"),
    ("santa claus", "Babbo Natale", "Papá Noel", "Père Noël"), ("snowman", "Pupazzo di neve", "Muñeco de nieve", "Bonhomme de neige"),
    ("gingerbread man", "Omino di pan di zenzero", "Hombre de jengibre", "Bonhomme en pain d'épices"),
    ("christmas tree", "Albero di Natale", "Árbol de Navidad", "Sapin de Noël"),
    ("christmas ornament ball", "Pallina di Natale", "Bola de Navidad", "Boule de Noël"),
    ("christmas stocking", "Calza della Befana", "Calcetín navideño", "Chaussette de Noël"),
    ("mitten", "Muffola", "Manopla", "Moufle"), ("holly", "Agrifoglio", "Acebo", "Houx"), ("candy cane", "Bastoncino di zucchero", "Bastón de caramelo", "Sucre d'orge"),
    ("snowflake", "Fiocco di neve", "Copo de nieve", "Flocon de neige"), ("bell", "Campana", "Campana", "Cloche"),
    ("gift box", "Regalo", "Regalo", "Cadeau"), ("star", "Stella", "Estrella", "Étoile"), ("moon", "Luna", "Luna", "Lune"),
    ("sun", "Sole", "Sol", "Soleil"), ("cloud", "Nuvola", "Nube", "Nuage"), ("rainbow", "Arcobaleno", "Arcoíris", "Arc-en-ciel"),
    ("easter egg", "Uovo di Pasqua", "Huevo de Pascua", "Œuf de Pâques"), ("heart", "Cuore", "Corazón", "Cœur"),
    ("house", "Casetta", "Casita", "Maisonnette"), ("castle", "Castello", "Castillo", "Château"),
    ("lighthouse", "Faro", "Faro", "Phare"), ("church", "Chiesa", "Iglesia", "Église"),
    ("mountain landscape", "Montagne", "Montañas", "Montagnes"), ("tree", "Albero", "Árbol", "Arbre"),
    ("palm tree", "Palma", "Palmera", "Palmier"), ("mushroom", "Fungo", "Seta", "Champignon"),
    ("cactus", "Cactus", "Cactus", "Cactus"), ("leaf", "Foglia", "Hoja", "Feuille"), ("rose", "Rosa", "Rosa", "Rose"),
    ("tulip", "Tulipano", "Tulipán", "Tulipe"), ("sunflower", "Girasole", "Girasol", "Tournesol"),
    ("daisy", "Margherita", "Margarita", "Marguerite"), ("lavender", "Lavanda", "Lavanda", "Lavande"),
    ("poppy", "Papavero", "Amapola", "Coquelicot"), ("lily", "Giglio", "Lirio", "Lys"), ("orchid", "Orchidea", "Orquídea", "Orchidée"),
    ("lotus flower", "Fiore di loto", "Flor de loto", "Fleur de lotus"), ("bouquet of flowers", "Mazzo di fiori", "Ramo de flores", "Bouquet de fleurs"),
    ("flower", "Fiore", "Flor", "Fleur"), ("flower wreath", "Ghirlanda di fiori", "Corona de flores", "Couronne de fleurs"),
    ("apple", "Mela", "Manzana", "Pomme"), ("strawberry", "Fragola", "Fresa", "Fraise"), ("cherry", "Ciliegie", "Cerezas", "Cerises"),
    ("lemon", "Limone", "Limón", "Citron"), ("pear", "Pera", "Pera", "Poire"), ("watermelon", "Anguria", "Sandía", "Pastèque"),
    ("pineapple", "Ananas", "Piña", "Ananas"), ("carrot", "Carota", "Zanahoria", "Carotte"),
    ("cupcake", "Cupcake", "Magdalena", "Cupcake"), ("cake", "Torta", "Pastel", "Gâteau"), ("ice cream", "Gelato", "Helado", "Glace"),
    ("donut", "Ciambella", "Dona", "Beignet"), ("coffee cup", "Tazza di caffè", "Taza de café", "Tasse de café"),
    ("teapot", "Teiera", "Tetera", "Théière"), ("wine glass", "Calice di vino", "Copa de vino", "Verre de vin"),
    ("car", "Automobile", "Coche", "Voiture"), ("truck", "Camion", "Camión", "Camion"), ("tractor", "Trattore", "Tractor", "Tracteur"),
    ("train", "Treno", "Tren", "Train"), ("airplane", "Aereo", "Avión", "Avion"), ("helicopter", "Elicottero", "Helicóptero", "Hélicoptère"),
    ("boat", "Barca", "Barco", "Bateau"), ("sailboat", "Barca a vela", "Velero", "Voilier"), ("anchor", "Ancora", "Ancla", "Ancre"),
    ("bicycle", "Bicicletta", "Bicicleta", "Vélo"), ("motorcycle", "Moto", "Moto", "Moto"), ("rocket", "Razzo", "Cohete", "Fusée"),
    ("hot air balloon", "Mongolfiera", "Globo aerostático", "Montgolfière"), ("camper van", "Camper", "Autocaravana", "Camping-car"),
    ("sewing machine", "Macchina da cucire", "Máquina de coser", "Machine à coudre"), ("scissors", "Forbici", "Tijeras", "Ciseaux"),
    ("spool of thread", "Rocchetto di filo", "Carrete de hilo", "Bobine de fil"), ("ball of yarn", "Gomitolo", "Ovillo", "Pelote de laine"),
    ("button", "Bottone", "Botón", "Bouton"), ("crown", "Corona", "Corona", "Couronne"), ("key", "Chiave", "Llave", "Clé"),
    ("feather", "Piuma", "Pluma", "Plume"), ("dreamcatcher", "Acchiappasogni", "Atrapasueños", "Attrape-rêves"),
    ("mandala", "Mandala", "Mandala", "Mandala"), ("decorative frame", "Cornice", "Marco", "Cadre"),
    ("ornamental border", "Bordura", "Cenefa", "Bordure"), ("monogram letter", "Monogramma", "Monograma", "Monogramme"),
    ("text lettering", "Scritta", "Letrero", "Inscription"), ("baby", "Bimbo", "Bebé", "Bébé"),
    ("baby bottle", "Biberon", "Biberón", "Biberon"), ("pacifier", "Ciuccio", "Chupete", "Tétine"), ("stork", "Cicogna", "Cigüeña", "Cigogne"),
    ("girl", "Bambina", "Niña", "Fillette"), ("boy", "Bambino", "Niño", "Garçon"), ("woman portrait", "Ritratto di donna", "Retrato de mujer", "Portrait de femme"),
    ("ballerina", "Ballerina", "Bailarina", "Danseuse"), ("doll", "Bambola", "Muñeca", "Poupée"), ("robot", "Robot", "Robot", "Robot"),
    ("clown", "Pagliaccio", "Payaso", "Clown"), ("pirate", "Pirata", "Pirata", "Pirate"), ("knight", "Cavaliere", "Caballero", "Chevalier"),
    ("soccer ball", "Pallone", "Balón", "Ballon"), ("guitar", "Chitarra", "Guitarra", "Guitare"), ("music notes", "Note musicali", "Notas musicales", "Notes de musique"),
    ("book", "Libro", "Libro", "Livre"), ("pencil", "Matita", "Lápiz", "Crayon"), ("school bag", "Zainetto", "Mochila", "Cartable"),
    ("camera", "Macchina fotografica", "Cámara", "Appareil photo"), ("umbrella", "Ombrello", "Paraguas", "Parapluie"),
    ("shoe", "Scarpa", "Zapato", "Chaussure"), ("dress", "Vestito", "Vestido", "Robe"), ("hat", "Cappello", "Sombrero", "Chapeau"),
    ("glasses", "Occhiali", "Gafas", "Lunettes"), ("paw print", "Zampa", "Huella", "Empreinte de patte"),
    ("cross", "Croce", "Cruz", "Croix"), ("dove", "Colomba", "Paloma", "Colombe"), ("wedding rings", "Fedi nuziali", "Anillos de boda", "Alliances"),
    ("bride and groom", "Sposi", "Novios", "Mariés"), ("birthday cake with candles", "Torta di compleanno", "Pastel de cumpleaños", "Gâteau d'anniversaire"),
    ("balloon", "Palloncino", "Globo", "Ballon de baudruche"), ("fire truck", "Camion dei pompieri", "Camión de bomberos", "Camion de pompiers"),
    ("nurse", "Infermiera", "Enfermera", "Infirmière"), ("chef", "Cuoco", "Cocinero", "Cuisinier"),
    ("tools hammer wrench", "Attrezzi", "Herramientas", "Outils"), ("bow ribbon", "Fiocco", "Lazo", "Nœud"),
    ("lips", "Labbra", "Labios", "Lèvres"), ("eye", "Occhio", "Ojo", "Œil"), ("hand", "Mano", "Mano", "Main"),
    ("cat face", "Muso di gatto", "Cara de gato", "Tête de chat"), ("dog face", "Muso di cane", "Cara de perro", "Tête de chien"),
    ("fox face", "Muso di volpe", "Cara de zorro", "Tête de renard"), ("bear face", "Muso di orso", "Cara de oso", "Tête d'ours"),
]
LINGUE = {"en": 0, "it": 1, "es": 2, "fr": 3}
# in inglese il nome mostrato non è la descrizione per SigLIP
EN = {"christmas ornament ball": "Christmas bauble", "tools hammer wrench": "Tools", "monogram letter": "Monogram",
      "text lettering": "Lettering", "mountain landscape": "Mountains", "bow ribbon": "Bow", "woman portrait": "Portrait of a woman",
      "birthday cake with candles": "Birthday cake", "decorative frame": "Frame", "ornamental border": "Border",
      "santa claus": "Santa Claus", "easter egg": "Easter egg", "christmas tree": "Christmas tree",
      "christmas stocking": "Christmas stocking", "ball of yarn": "Ball of yarn", "spool of thread": "Spool of thread",
      "bouquet of flowers": "Bouquet of flowers", "flower wreath": "Flower wreath", "paw print": "Paw print"}

VERSIONE = 1                                                # cambia se cambia il vocabolario: si ricalcolano le impronte

# nomi che non dicono il soggetto: generati da programmi, fotocamere, siti
_BRUTTI = [r"^immagine( chatgpt)?\b", r"^image\b", r"^img[\s_\-]*\d", r"^dsc[\s_\-]*\d", r"^pxl[\s_\-]*\d",
           r"^screenshot", r"^schermata", r"^chatgpt", r"^dall[\s·\-_]*e", r"^untitled", r"^senza titolo", r"^sin título",
           r"^sans titre", r"^nuovo disegno", r"^new design", r"^download", r"^file\s*\d*$", r"^foto\s*\d*$",
           r"^photo\s*\d*$", r"^disegno\s*\d*$", r"^design\s*\d*$", r"^bozza\b", r"^[0-9a-f]{8}-[0-9a-f]{4}", r"^[\d\s_\-.,()]+$"]


_RX_BRUTTI = re.compile("|".join(f"(?:{r})" for r in _BRUTTI))


def brutto(nome):
    """Il nome non dice cosa raffigura (Immagine ChatGPT…, IMG_1234, Senza titolo, solo numeri)."""
    n = os.path.splitext(os.path.basename(nome or ""))[0].strip().lower()
    return not n or bool(_RX_BRUTTI.search(n))


def nome_pulito(nome):
    """Nome valido per un file di Windows (senza \\ / : * ? " < > |), al massimo 100 caratteri."""
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", nome or "")
    n = re.sub(r"\s+", " ", n).strip().strip(".").strip()
    return n[:100].rstrip()


_VOC = [None]


def impronte(emb_testo, cartella):
    """Impronte SigLIP del vocabolario (una volta sola, poi da _catalogo/nomi_vocab.npy)."""
    if _VOC[0] is not None:
        return _VOC[0]
    f = os.path.join(cartella, "nomi_vocab.npy")
    try:
        e = np.load(f)
        if e.shape[0] == len(VOCAB) + 1 and int(e[-1, 0]) == VERSIONE:
            _VOC[0] = e[:-1]
            return _VOC[0]
    except (OSError, ValueError):
        pass
    e = np.stack([emb_testo(f"an embroidery design of a {v[0]}") for v in VOCAB]).astype(np.float32)
    try:
        fine = np.zeros((1, e.shape[1]), np.float32)
        fine[0, 0] = VERSIONE
        np.save(f, np.vstack([e, fine]))
    except OSError:
        pass
    _VOC[0] = e
    return e


def suggerisci(emb_img, emb_testo, cartella, lingua="it", quanti=3):
    """[nome, ...] dal più probabile: i soggetti più vicini all'immagine."""
    if emb_img is None:
        return []
    v = impronte(emb_testo, cartella)
    s = v @ (np.asarray(emb_img, np.float32) / (np.linalg.norm(emb_img) or 1))
    k = LINGUE.get(lingua, 1)
    out = []
    for j in np.argsort(-s):
        n = VOCAB[j][k] if k else EN.get(VOCAB[j][0], VOCAB[j][0][:1].upper() + VOCAB[j][0][1:])
        if n not in out:
            out.append(n)
        if len(out) >= quanti:
            break
    return out


# ---------------- con la chiave DeepSeek (Impostazioni → Servizi facoltativi): nomi più descrittivi ----------------
_LINGUA_AI = {"it": "italiano", "en": "English", "es": "español", "fr": "français"}


def nomi_ai(img, lingua="it", quanti=3, timeout=60):
    """[nome, ...] chiesti a DeepSeek guardando l'immagine (PIL). ~2-6 s, ~1000 token. Senza chiave: []."""
    import base64
    import io
    import json
    import urllib.request
    import aiuto_ai as AI
    k = AI.chiave()
    if not k or img is None:
        return []
    im = img.convert("RGB")
    im.thumbnail((512, 512))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    testo = (f"This is an embroidery design. Suggest {quanti} short names in {_LINGUA_AI.get(lingua, 'italiano')} "
             "(2-5 words, only the first letter capitalized) saying what it depicts, best first. Do not use words like "
             "'embroidery', 'embroidered', 'design' or 'pattern'. No brand names or names of copyrighted characters. "
             'Answer ONLY with JSON {"nomi": ["...", "..."]}.')
    corpo = {"model": AI.MODELLO, "messages": [{"role": "user", "content": [
        {"type": "text", "text": testo},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}]}],
        "response_format": {"type": "json_object"}, "temperature": 0.3, "reasoning_effort": "low"}
    req = urllib.request.Request(AI.URL, data=json.dumps(corpo).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + k})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.load(r)
    nomi = json.loads(out["choices"][0]["message"]["content"]).get("nomi") or []
    pul = []
    for n in nomi:
        n = nome_pulito(str(n))
        if n and n not in pul:
            pul.append(n[:1].upper() + n[1:])
    return pul[:quanti]
