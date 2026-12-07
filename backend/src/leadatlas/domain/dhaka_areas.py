"""Areas of Dhaka a person can name in a search, and where they are.

Each centre is the median position of the businesses whose address names the area, measured on
the collected data in December 2026 (Google leads and Overture places, about 130,000), so it
follows where the businesses are rather than a map label. The radius in km is how far from the
centre a lead may be when its address does not name the area: one neighbourhood is small, a
town is wide. Aliases are what people type: English, common Banglish spellings and Bangla.
"""

from collections.abc import Mapping
from typing import Final, NamedTuple

from leadatlas.domain.typed_text import words


class Area(NamedTuple):
    """One area. ``aliases`` are normalised word tuples; ``key`` is stable for links."""

    key: str
    name: str
    aliases: tuple[tuple[str, ...], ...]
    lat: float
    lng: float
    radius_km: float


# (name, what people type comma separated, centre latitude, longitude, radius km)
_AREAS: Final[tuple[tuple[str, str, float, float, float], ...]] = (
    ("Gulshan", "gulshan, gulsan, গুলশান", 23.7834, 90.4156, 1.2),
    ("Gulshan 1", "gulshan 1, gulshan circle 1, গুলশান ১", 23.7807, 90.4142, 0.7),
    ("Gulshan 2", "gulshan 2, gulshan circle 2, গুলশান ২", 23.7924, 90.4147, 0.7),
    ("Banani", "banani, বনানী", 23.7926, 90.404, 1.0),
    ("Banani DOHS", "banani dohs, বনানী ডিওএইচএস", 23.7924, 90.3994, 0.4),
    ("Baridhara", "baridhara, বারিধারা", 23.8049, 90.4185, 1.0),
    ("Baridhara DOHS", "baridhara dohs, বারিধারা ডিওএইচএস", 23.812, 90.413, 1.0),
    ("Bashundhara", "bashundhara, basundhara, bashundhara r/a, বসুন্ধরা", 23.8112, 90.4228, 1.5),
    ("Badda", "badda, বাড্ডা", 23.7805, 90.4253, 1.2),
    ("Merul Badda", "merul badda, merul, মেরুল বাড্ডা", 23.7716, 90.4262, 1.0),
    ("Uttar Badda", "uttar badda, উত্তর বাড্ডা", 23.7852, 90.4265, 1.0),
    ("Notun Bazar", "notun bazar, nutun bazar, নতুন বাজার", 23.796, 90.4237, 1.0),
    ("Kuril", "kuril, কুড়িল", 23.8155, 90.4215, 0.8),
    ("Vatara", "vatara, bhatara, ভাটারা", 23.8032, 90.4237, 1.0),
    ("Nikunja", "nikunja, নিকুঞ্জ", 23.8302, 90.4172, 0.8),
    ("Khilkhet", "khilkhet, খিলক্ষেত", 23.8307, 90.4194, 1.0),
    ("Airport", "airport, বিমানবন্দর", 23.8162, 90.4046, 1.0),
    ("Uttara", "uttara, উত্তরা", 23.8691, 90.3927, 2.5),
    ("Dakshinkhan", "dakshinkhan, dokkhinkhan, দক্ষিণখান", 23.8525, 90.4167, 1.0),
    ("Uttarkhan", "uttarkhan, উত্তরখান", 23.8724, 90.4223, 1.0),
    ("Ashkona", "ashkona, আশকোনা", 23.8516, 90.4156, 1.0),
    ("Abdullahpur", "abdullahpur, আব্দুল্লাহপুর", 23.8771, 90.4005, 1.0),
    ("Tongi", "tongi, টঙ্গী", 23.9009, 90.3995, 2.5),
    ("Gazipur", "gazipur, গাজীপুর", 23.8973, 90.4, 4.0),
    ("Mirpur", "mirpur, মিরপুর", 23.8019, 90.3687, 2.0),
    ("Mirpur 1", "mirpur 1, মিরপুর ১", 23.7967, 90.3546, 0.7),
    ("Mirpur 2", "mirpur 2, মিরপুর ২", 23.802, 90.3644, 0.7),
    ("Mirpur 6", "mirpur 6, মিরপুর ৬", 23.8094, 90.3659, 0.7),
    ("Mirpur 10", "mirpur 10, মিরপুর ১০", 23.8065, 90.3689, 0.7),
    ("Mirpur 11", "mirpur 11, মিরপুর ১১", 23.8167, 90.3693, 0.7),
    ("Mirpur 12", "mirpur 12, মিরপুর ১২", 23.8255, 90.3689, 0.7),
    ("Mirpur 13", "mirpur 13, মিরপুর ১৩", 23.8062, 90.3777, 0.7),
    ("Mirpur 14", "mirpur 14, মিরপুর ১৪", 23.7994, 90.3832, 0.7),
    ("Mirpur DOHS", "mirpur dohs, মিরপুর ডিওএইচএস", 23.8346, 90.3695, 1.0),
    ("Pallabi", "pallabi, pollobi, পল্লবী", 23.8232, 90.3652, 1.0),
    ("Kafrul", "kafrul, কাফরুল", 23.7915, 90.3793, 1.0),
    ("Kazipara", "kazipara, কাজীপাড়া", 23.7977, 90.3725, 1.0),
    ("Shewrapara", "shewrapara, sheorapara, শেওড়াপাড়া", 23.7904, 90.3748, 0.6),
    ("Agargaon", "agargaon, আগারগাঁও", 23.7787, 90.3728, 0.8),
    ("Sher-e-Bangla Nagar", "sher e bangla nagar, শেরেবাংলা নগর", 23.7738, 90.3728, 1.0),
    ("Kallyanpur", "kallyanpur, kalyanpur, কল্যাণপুর", 23.7798, 90.3609, 0.6),
    ("Gabtoli", "gabtoli, gabtali, গাবতলী", 23.7819, 90.3472, 1.0),
    ("Darus Salam", "darus salam, darussalam, দারুস সালাম", 23.7821, 90.354, 1.0),
    ("Shyamoli", "shyamoli, shamoli, শ্যামলী", 23.7743, 90.3654, 1.0),
    ("Adabor", "adabor, adabar, আদাবর", 23.7713, 90.3579, 1.0),
    ("Mohammadpur", "mohammadpur, mohammodpur, mohammedpur, মোহাম্মদপুর", 23.762, 90.3613, 1.3),
    ("Shekhertek", "shekhertek, শেখেরটেক", 23.7683, 90.3563, 0.5),
    ("Bosila", "bosila, বসিলা", 23.7501, 90.3529, 1.0),
    ("Lalmatia", "lalmatia, লালমাটিয়া", 23.7565, 90.369, 1.0),
    ("Dhanmondi", "dhanmondi, dhanmandi, ধানমন্ডি", 23.745, 90.3768, 1.2),
    ("Jigatola", "jigatola, জিগাতলা", 23.7391, 90.3732, 0.7),
    ("Science Lab", "science lab, সায়েন্স ল্যাব", 23.7385, 90.3838, 0.6),
    ("Kalabagan", "kalabagan, কলাবাগান", 23.7488, 90.3815, 0.6),
    ("Panthapath", "panthapath, পান্থপথ", 23.7514, 90.3869, 0.7),
    ("Green Road", "green road, গ্রিন রোড", 23.7506, 90.3872, 1.0),
    ("Hazaribagh", "hazaribagh, হাজারীবাগ", 23.7367, 90.3687, 1.0),
    ("Rayer Bazar", "rayer bazar, rayerbazar, রায়েরবাজার", 23.7447, 90.3654, 1.0),
    ("New Market", "new market, নিউ মার্কেট", 23.7339, 90.3836, 1.0),
    ("Elephant Road", "elephant road, এলিফ্যান্ট রোড", 23.7389, 90.3872, 1.0),
    ("Nilkhet", "nilkhet, নীলক্ষেত", 23.7331, 90.3869, 0.5),
    ("Azimpur", "azimpur, আজিমপুর", 23.7261, 90.3839, 0.8),
    ("Lalbagh", "lalbagh, লালবাগ", 23.7206, 90.3861, 1.0),
    ("Chawkbazar", "chawkbazar, chowk bazar, চকবাজার", 23.7162, 90.396, 1.0),
    ("Bangshal", "bangshal, বংশাল", 23.7175, 90.4045, 0.5),
    ("Sadarghat", "sadarghat, সদরঘাট", 23.7076, 90.4102, 1.0),
    ("Islampur", "islampur, ইসলামপুর", 23.7101, 90.4063, 0.4),
    ("Wari", "wari, ওয়ারী", 23.7185, 90.4164, 1.0),
    ("Sutrapur", "sutrapur, সূত্রাপুর", 23.7073, 90.4191, 0.8),
    ("Gendaria", "gendaria, গেন্ডারিয়া", 23.7047, 90.4243, 0.8),
    ("Jatrabari", "jatrabari, যাত্রাবাড়ী", 23.7087, 90.4337, 1.0),
    ("Demra", "demra, ডেমরা", 23.7171, 90.4763, 2.0),
    ("Shyampur", "shyampur, শ্যামপুর", 23.6881, 90.4386, 1.0),
    ("Motijheel", "motijheel, motijhil, মতিঝিল", 23.7286, 90.418, 0.8),
    ("Dilkusha", "dilkusha, দিলকুশা", 23.7267, 90.4179, 0.4),
    ("Paltan", "paltan, purana paltan, naya paltan, পল্টন", 23.7319, 90.4121, 0.6),
    ("Kakrail", "kakrail, কাকরাইল", 23.7375, 90.409, 1.0),
    ("Segunbagicha", "segunbagicha, সেগুনবাগিচা", 23.7334, 90.4073, 0.4),
    ("Shantinagar", "shantinagar, শান্তিনগর", 23.7392, 90.4132, 0.4),
    ("Malibagh", "malibagh, মালিবাগ", 23.7475, 90.4145, 0.9),
    ("Mouchak", "mouchak, মৌচাক", 23.7453, 90.4125, 1.0),
    ("Moghbazar", "moghbazar, mogbazar, মগবাজার", 23.7491, 90.4046, 1.0),
    ("Eskaton", "eskaton, ইস্কাটন", 23.7468, 90.3986, 0.4),
    ("Ramna", "ramna, রমনা", 23.7409, 90.4048, 1.0),
    ("Shahbag", "shahbag, shahbagh, শাহবাগ", 23.7385, 90.3943, 0.8),
    ("Kamalapur", "kamalapur, কমলাপুর", 23.729, 90.4247, 0.9),
    ("Fakirapool", "fakirapool, fakirapul, ফকিরাপুল", 23.7322, 90.4163, 0.5),
    ("Khilgaon", "khilgaon, খিলগাঁও", 23.7491, 90.4263, 1.0),
    ("Basabo", "basabo, bashabo, বাসাবো", 23.7402, 90.4316, 0.9),
    ("Mugda", "mugda, মুগদা", 23.7292, 90.4316, 1.0),
    ("Rampura", "rampura, রামপুরা", 23.7612, 90.424, 1.0),
    ("Banasree", "banasree, banashree, বনশ্রী", 23.7609, 90.4321, 1.0),
    ("Aftabnagar", "aftabnagar, আফতাবনগর", 23.7656, 90.4274, 1.0),
    ("Hatirjheel", "hatirjheel, hatirjhil, হাতিরঝিল", 23.7606, 90.4123, 1.0),
    ("Tejgaon", "tejgaon, তেজগাঁও", 23.7654, 90.3981, 1.0),
    ("Farmgate", "farmgate, farm gate, ফার্মগেট", 23.7566, 90.3893, 1.0),
    ("Karwan Bazar", "karwan bazar, kawran bazar, kawran bazaar, কারওয়ান বাজার",
     23.7519, 90.3931, 1.0),
    ("Mohakhali", "mohakhali, মহাখালী", 23.7797, 90.3985, 1.0),
    ("Mohakhali DOHS", "mohakhali dohs, মহাখালী ডিওএইচএস", 23.7799, 90.3946, 1.0),
    ("Niketan", "niketan, নিকেতন", 23.7736, 90.4109, 1.0),
    ("Cantonment", "cantonment, ক্যান্টনমেন্ট", 23.8129, 90.3933, 1.5),
    ("Savar", "savar, সাভার", 23.8488, 90.2622, 4.0),
    ("Ashulia", "ashulia, আশুলিয়া", 23.8851, 90.319, 4.0),
    ("Keraniganj", "keraniganj, কেরানীগঞ্জ", 23.7008, 90.3796, 3.0),
    ("Narayanganj", "narayanganj, নারায়ণগঞ্জ", 23.6313, 90.4999, 4.0),
)  # fmt: skip


def _key(name: str) -> str:
    return "-".join(words(name))


def _area(name: str, typed: str, lat: float, lng: float, radius_km: float) -> Area:
    aliases = tuple(dict.fromkeys(words(alias) for alias in typed.split(",") if alias.strip()))
    return Area(_key(name), name, aliases, lat, lng, radius_km)


AREAS: Final[tuple[Area, ...]] = tuple(_area(*row) for row in _AREAS)
_BY_KEY: Final[Mapping[str, Area]] = {area.key: area for area in AREAS}


def area_by_key(key: str) -> Area | None:
    """The area with ``key``, or ``None`` when there is none."""
    return _BY_KEY.get(key)
