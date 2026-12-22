"""Facility HFR codes, and districts renamed to their council names

Facilities get the Health Facility Registry code (unique when set). The 2012 gazetteer districts that the FHI360
facility list names by council are renamed to that council name (Iringa → Iringa DC, Iringa Urban → Iringa MC, …),
so the Region → Council → Ward → Facility pickers match the facility list. Ids are unchanged, so placements, scopes
and reports keep pointing at the same rows. A district is left as it is when its region already has a district
with the new name. The facilities themselves, and the newer councils and wards they need, are added by the seed
from backend/data/tz_facilities.csv.

Revision ID: f7a2c5e81d34
Revises: e3c1a8f05b72
"""
import sqlalchemy as sa
from alembic import op

revision = "f7a2c5e81d34"
down_revision = "e3c1a8f05b72"
branch_labels = None
depends_on = None

# (region, 2012 gazetteer district, council name)
RENAMES = [
    ('Arusha', 'Arusha Urban', 'Arusha CC'),
    ('Dar es Salaam', 'Ilala', 'Ilala MC'),
    ('Dar es Salaam', 'Kinondoni', 'Kinondoni MC'),
    ('Dar es Salaam', 'Temeke', 'Temeke MC'),
    ('Dodoma', 'Dodoma Urban', 'Dodoma MC'),
    ('Geita', 'Chato', 'Chato DC'),
    ('Iringa', 'Iringa', 'Iringa DC'),
    ('Iringa', 'Iringa Urban', 'Iringa MC'),
    ('Iringa', 'Kilolo', 'Kilolo DC'),
    ('Iringa', 'Mafinga Township Authority', 'Mafinga TC'),
    ('Iringa', 'Mufindi', 'Mufindi DC'),
    ('Kagera', 'Bukoba Urban', 'Bukoba MC'),
    ('Kagera', 'Karagwe', 'Karagwe DC'),
    ('Katavi', 'Mpanda Urban', 'Mpanda MC'),
    ('Kigoma', 'Kigoma  Urban', 'Kigoma Ujiji MC'),
    ('Kilimanjaro', 'Moshi Urban', 'Moshi MC'),
    ('Lindi', 'Kilwa', 'Kilwa DC'),
    ('Lindi', 'Lindi Urban', 'Lindi MC'),
    ('Lindi', 'Liwale', 'Liwale DC'),
    ('Lindi', 'Nachingwea', 'Nachingwea DC'),
    ('Lindi', 'Ruangwa', 'Ruangwa DC'),
    ('Manyara', 'Babati Urban', 'Babati TC'),
    ('Mara', 'Musoma Urban', 'Musoma MC'),
    ('Mbeya', 'Mbeya Urban', 'Mbeya CC'),
    ('Mbeya', 'Rungwe', 'Rungwe DC'),
    ('Morogoro', 'Gairo', 'Gairo DC'),
    ('Morogoro', 'Kilosa', 'Kilosa DC'),
    ('Morogoro', 'Morogoro', 'Morogoro DC'),
    ('Morogoro', 'Morogoro Urban', 'Morogoro MC'),
    ('Morogoro', 'Mvomero', 'Mvomero DC'),
    ('Morogoro', 'Ulanga', 'Ulanga DC'),
    ('Mtwara', 'Masasi', 'Masasi DC'),
    ('Mtwara', 'Masasi  Township Authority', 'Masasi TC'),
    ('Mtwara', 'Mtwara', 'Mtwara DC'),
    ('Mtwara', 'Mtwara Urban', 'Mtwara MC'),
    ('Mtwara', 'Nanyumbu', 'Nanyumbu DC'),
    ('Mtwara', 'Newala', 'Newala DC'),
    ('Mtwara', 'Tandahimba', 'Tandahimba DC'),
    ('Mwanza', 'Nyamagana', 'Nyamagana MC'),
    ('Njombe', 'Ludewa', 'Ludewa DC'),
    ('Njombe', 'Makambako Township Authority', 'Makambako TC'),
    ('Njombe', 'Makete', 'Makete DC'),
    ('Njombe', 'Njombe', 'Njombe DC'),
    ('Njombe', 'Njombe Urban', 'Njombe TC'),
    ('Njombe', "Wanging'ombe", "Wanging'ombe DC"),
    ('Pwani', 'Kibaha Urban', 'Kibaha TC'),
    ('Rukwa', 'Sumbawanga Urban', 'Sumbawanga MC'),
    ('Ruvuma', 'Mbinga', 'Mbinga DC'),
    ('Ruvuma', 'Namtumbo', 'Namtumbo DC'),
    ('Ruvuma', 'Nyasa', 'Nyasa DC'),
    ('Ruvuma', 'Songea', 'Songea DC'),
    ('Ruvuma', 'Songea Urban', 'Songea MC'),
    ('Ruvuma', 'Tunduru', 'Tunduru DC'),
    ('Shinyanga', 'Kahama Township Authority', 'Kahama MC'),
    ('Shinyanga', 'Shinyanga Urban', 'Shinyanga MC'),
    ('Singida', 'Singida Urban', 'Singida MC'),
    ('Songwe', 'Mbozi', 'Mbozi DC'),
    ('Songwe', 'Songwe', 'Songwe DC'),
    ('Tabora', 'Tabora Urban', 'Tabora MC'),
    ('Tanga', 'Tanga Urban', 'Tanga CC'),
]

_RENAME = sa.text("""
    UPDATE districts d SET name = :new
    FROM regions r
    WHERE r.id = d.region_id AND lower(r.name) = lower(:region)
      AND lower(regexp_replace(d.name, '\\s+', ' ', 'g')) = lower(regexp_replace(:old, '\\s+', ' ', 'g'))
      AND NOT EXISTS (SELECT 1 FROM districts o WHERE o.region_id = d.region_id AND lower(o.name) = lower(:new))
""")


def upgrade():
    op.add_column("facilities", sa.Column("hfr_code", sa.String(20), nullable=True))
    op.create_unique_constraint(op.f("uq_facilities_hfr_code"), "facilities", ["hfr_code"])
    bind = op.get_bind()
    for region, old, new in RENAMES:
        bind.execute(_RENAME, {"region": region, "old": old, "new": new})


def downgrade():
    bind = op.get_bind()
    for region, old, new in RENAMES:
        bind.execute(_RENAME, {"region": region, "old": new, "new": old})
    op.drop_constraint(op.f("uq_facilities_hfr_code"), "facilities", type_="unique")
    op.drop_column("facilities", "hfr_code")
