"""Cuántos ejemplos genera cada propiedad. En CI Hypothesis repite siempre los mismos (su perfil «ci»), para que un PR no falle
por azar; en una computadora son nuevos en cada corrida. Búsqueda larga: pytest tests_propiedades --hypothesis-profile=largo"""

from hypothesis import settings

settings.register_profile("conector", settings(), max_examples=300, deadline=None)
settings.register_profile("largo", settings(), max_examples=5000, deadline=None)
settings.load_profile("conector")
