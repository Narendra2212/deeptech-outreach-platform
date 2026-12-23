"""Subjects to look into. Not a statement of what applies.

Each is added as *undetermined*, with no rule and no date. The link is the
authority's own site, as a place to start.
"""

from src.compliance.models import Category, Profession

_CA, _CS, _LAW, _REG = (
    Profession.CHARTERED_ACCOUNTANT,
    Profession.COMPANY_SECRETARY,
    Profession.LAWYER,
    Profession.REGULATORY_CONSULTANT,
)
_MCA = ("Ministry of Corporate Affairs", "https://www.mca.gov.in")
_GST = ("Goods and Services Tax Network", "https://www.gst.gov.in")
_TAX = ("Income Tax Department", "https://www.incometax.gov.in")
_IP = ("Office of the Controller General of Patents, Designs and Trade Marks",
       "https://ipindia.gov.in")  # fmt: skip
_DGCA = ("Directorate General of Civil Aviation", "https://www.dgca.gov.in")
_NONE = (None, None)

#: key, requirement, category, profession, (authority, site)
STARTER = (
    ("incorporation", "Incorporation documents on file", Category.CORPORATE, _CS, _MCA),
    ("mca_filings", "Filings with the registrar of companies", Category.CORPORATE, _CS, _MCA),
    ("annual_filings", "Annual company filings", Category.CORPORATE, _CS, _MCA),
    ("board_meetings", "Board meetings and resolutions", Category.CORPORATE, _CS, _MCA),
    ("shareholders", "Shareholder records", Category.CORPORATE, _CS, _MCA),
    ("registers", "Statutory registers", Category.CORPORATE, _CS, _MCA),
    ("gst", "GST registration and returns", Category.TAX, _CA, _GST),
    ("income_tax", "Income tax payments and return", Category.TAX, _CA, _TAX),
    ("tds", "Tax deducted at source", Category.TAX, _CA, _TAX),
    ("udyam", "Udyam (MSME) registration", Category.RECOGNITION, _CS,
     ("Ministry of Micro, Small and Medium Enterprises", "https://udyamregistration.gov.in")),
    ("dpiit", "DPIIT startup recognition", Category.RECOGNITION, _CS,
     ("Department for Promotion of Industry and Internal Trade",
      "https://www.startupindia.gov.in")),
    ("employment", "Employment registrations, contributions and policies", Category.EMPLOYMENT, _LAW,
     ("Ministry of Labour and Employment", "https://labour.gov.in")),
    ("contracts", "Customer agreements in force", Category.CONTRACT, _LAW, _NONE),
    ("vendor_contracts", "Vendor agreements in force", Category.CONTRACT, _LAW, _NONE),
    ("ndas", "Confidentiality agreements in force", Category.CONTRACT, _LAW, _NONE),
    ("trademarks", "Trade marks", Category.INTELLECTUAL_PROPERTY, _LAW, _IP),
    ("patents", "Patents", Category.INTELLECTUAL_PROPERTY, _LAW, _IP),
    ("licences", "Business licences and certificates", Category.LICENCE, _LAW, _NONE),
    ("insurance", "Insurance policies", Category.INSURANCE, _LAW, _NONE),
    ("drone_type", "Certification of the drones we make", Category.DRONE, _REG, _DGCA),
    ("drone_registration", "Registration of the drones we fly", Category.DRONE, _REG, _DGCA),
    ("drone_pilot", "Pilot certification", Category.DRONE, _REG, _DGCA),
    ("drone_airspace", "Permission to fly at a site", Category.DRONE, _REG, _DGCA),
    ("drone_testing", "Permission for test flights", Category.DRONE, _REG, _DGCA),
    ("drone_import", "Import of drones and components", Category.DRONE, _REG,
     ("Directorate General of Foreign Trade", "https://www.dgft.gov.in")),
    ("drone_radio", "Radio equipment and spectrum", Category.DRONE, _REG,
     ("Department of Telecommunications", "https://dot.gov.in")),
)  # fmt: skip
