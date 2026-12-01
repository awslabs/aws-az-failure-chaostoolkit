#!/usr/bin/env python
"""aws-az-failure-chaostoolkit extension builder and installer"""

import io

import setuptools

name = "aws-az-failure-chaostoolkit"
desc = "Custom Chaos Toolkit extension to simulate AZ failure on AWS resources"

with io.open("README.md", encoding="utf-8") as strm:
    long_desc = strm.read()

classifiers = [
    "Development Status :: 5 - Production/Stable",
    "Intended Audience :: Developers",
    "License :: Freely Distributable",
    "Operating System :: OS Independent",
    "License :: OSI Approved :: Apache Software License",
    "Programming Language :: Python",
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3.8",
    "Programming Language :: Python :: 3.9",
    "Programming Language :: Python :: 3.10",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
    "Programming Language :: Python :: 3.14",
    "Programming Language :: Python :: 3.15",
    "Programming Language :: Python :: Implementation",
    "Programming Language :: Python :: Implementation :: CPython",
]
author = "Farhan Angullia"
author_email = "angullia@amazon.com"
license = "Apache License Version 2.0"
packages = setuptools.find_packages(include=["azchaosaws", "azchaosaws.*"])
url = "https://github.com/awslabs/aws-az-failure-chaostoolkit"
download_url = "https://pypi.python.org/pypi/aws-az-failure-chaostoolkit"

install_require = []
with io.open("requirements.txt") as f:
    install_require = [l.strip() for l in f if not l.startswith("#")]

setup_params = dict(
    name=name,
    version="0.2.0",
    description=desc,
    long_description=long_desc,
    long_description_content_type="text/markdown",
    classifiers=classifiers,
    author=author,
    author_email=author_email,
    url=url,
    download_url=download_url,
    license=license,
    packages=packages,
    include_package_data=True,
    install_requires=install_require,
    python_requires=">=3.8",
)


def main():
    """Package installation entry point."""
    setuptools.setup(**setup_params)


if __name__ == "__main__":
    main()
