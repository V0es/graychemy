"""Sphinx configuration for the public Graychemy API."""

from importlib.metadata import version as package_version

project = "Graychemy"
release = package_version("graychemy")
extensions = ["sphinx.ext.autodoc", "sphinx.ext.napoleon"]
html_theme = "alabaster"
autodoc_typehints = "description"
