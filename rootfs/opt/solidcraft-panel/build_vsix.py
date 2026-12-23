#!/usr/bin/env python3
"""Packs the extension folder into a .vsix, the archive code-server installs.

  python3 build_vsix.py <extension folder> <out.vsix>

A .vsix is a ZIP with the extension under extension/, a manifest and a list
of content types. Written here instead of with the vsce tool, so the image
build needs nothing from npm for it. The extension has no dependencies and
no build step.
"""
import json
import os
import sys
import zipfile
from xml.sax.saxutils import escape, quoteattr

TYPES = {".json": "application/json", ".js": "application/javascript", ".css": "text/css",
         ".svg": "image/svg+xml", ".png": "image/png", ".md": "text/markdown",
         ".vsixmanifest": "text/xml"}


def main():
    source, target = sys.argv[1], sys.argv[2]
    with open(os.path.join(source, "package.json"), encoding="utf-8") as handle:
        package = json.load(handle)

    manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id={quoteattr(package["name"])} Version={quoteattr(package["version"])} Publisher={quoteattr(package["publisher"])}/>
    <DisplayName>{escape(package["displayName"])}</DisplayName>
    <Description xml:space="preserve">{escape(package["description"])}</Description>
    <Tags></Tags>
    <Categories>Other</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value={quoteattr(package["engines"]["vscode"])}/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value=""/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value=""/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace"/>
      <Property Id="Microsoft.VisualStudio.Code.LocalizedLanguages" Value=""/>
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
  </Assets>
</PackageManifest>
"""
    files = []
    for folder, _, names in os.walk(source):
        for name in sorted(names):
            path = os.path.join(folder, name)
            files.append((path, "extension/" + os.path.relpath(path, source).replace(os.sep, "/")))
    extensions = sorted({os.path.splitext(name)[1] for _, name in files} | {".vsixmanifest"})
    types = "".join(f'<Default Extension="{ext}" ContentType="{TYPES.get(ext, "application/octet-stream")}"/>'
                    for ext in extensions if ext)
    content_types = ('<?xml version="1.0" encoding="utf-8"?>\n'
                     f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">{types}</Types>\n')

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("extension.vsixmanifest", manifest)
        archive.writestr("[Content_Types].xml", content_types)
        for path, name in sorted(files, key=lambda item: item[1]):
            archive.write(path, name)
    print(f"{target}: {package['publisher']}.{package['name']} {package['version']}, {len(files)} files")


if __name__ == "__main__":
    main()
