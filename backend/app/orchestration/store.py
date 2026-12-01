"""!
@file store.py
@brief Версионированное хранилище сгенерированных IaC-артефактов (ТЗ 4.3.1).

Артефакты каждого применения спецификации складываются в каталог
<root>/<стенд>/v<версия>/ — отдельный файловый репозиторий платформы,
независимый от БД спецификаций.
"""
import re
from pathlib import Path
from typing import Dict, List, Optional

#: Белый список имён файлов артефактов (защита от path traversal).
ARTIFACT_NAMES = ("main.tf", "playbook.yml", "inventory.ovirt.yml")

_STAND_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class ArtifactStore:
    """! Файловое хранилище артефактов оркестрации."""

    def __init__(self, root: Path) -> None:
        """! @param root Корневой каталог хранилища (создаётся лениво)."""
        self._root = Path(root)

    def _version_dir(self, stand: str, version: int) -> Path:
        """! Каталог версии стенда с валидацией имени."""
        if not _STAND_RE.match(stand):
            raise ValueError(f"недопустимое имя стенда: {stand!r}")
        return self._root / stand / f"v{version}"

    def save(self, stand: str, version: int, files: Dict[str, str]) -> Path:
        """!
        @brief Сохраняет комплект артефактов версии стенда.
        @return Каталог версии.
        """
        target = self._version_dir(stand, version)
        target.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            if name not in ARTIFACT_NAMES:
                raise ValueError(f"недопустимое имя артефакта: {name!r}")
            (target / name).write_text(content, encoding="utf-8")
        return target

    def list_versions(self, stand: str) -> List[int]:
        """! Список версий с артефактами для стенда (возрастающий)."""
        base = self._root / stand
        if not base.is_dir():
            return []
        versions = []
        for entry in base.iterdir():
            if entry.is_dir() and entry.name.startswith("v") and entry.name[1:].isdigit():
                versions.append(int(entry.name[1:]))
        return sorted(versions)

    def list_files(self, stand: str, version: int) -> List[str]:
        """! Имена файлов артефактов указанной версии."""
        target = self._version_dir(stand, version)
        if not target.is_dir():
            return []
        return sorted(p.name for p in target.iterdir() if p.is_file())

    def read(self, stand: str, version: int, name: str) -> Optional[str]:
        """! Содержимое артефакта или None, если не найден."""
        if name not in ARTIFACT_NAMES:
            return None
        path = self._version_dir(stand, version) / name
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")
