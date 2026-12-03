"""Starts the trial server (part 12 section 4.2): the core, the generator and the models, put together.

The core does not import the generator (10.N6); this package is the one place that holds both. `worlds` wraps the
generator behind the panel's three ways in, `compose` builds one trial world per viewer, `main` makes the app.
"""
