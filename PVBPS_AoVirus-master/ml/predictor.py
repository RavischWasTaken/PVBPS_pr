"""Stub prediktoru pro budoucí lokální ML model (scikit-learn).

Tento modul definuje stabilní rozhraní, které může volat background worker.
Aktuální implementace je čistě offline stub vracející náhodné skóre z intervalu
``[0.0, 1.0]``. Později lze metodu ``predict`` nahradit načteným lokálním
modelem (např. ``joblib.load(config.DATA_DIR / "model.joblib")``).
"""

from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Mapping


@dataclass(frozen=True, slots=True)
class PredictionResult:
    """Strukturovaný výstup predikce nad extrahovanými příznaky."""

    score: float
    label: str
    model_version: str


class Predictor:
    """Offline ML prediktor (aktuálně náhodný stub připravený k rozšíření)."""

    MODEL_VERSION: str = "stub-0.1"

    def __init__(self, seed: int | None = None, threshold: float = 0.5) -> None:
        """Inicializuje prediktor.

        Args:
            seed: Volitelný seed pro reprodukovatelné testování stubu.
            threshold: Práh pro převod skóre na binární štítek.
        """
        self._rng = random.Random(seed)
        self.threshold = threshold

    def predict(self, features: Mapping[str, float]) -> float:
        """Vrátí skóre v intervalu ``[0.0, 1.0]`` pro zadaný vektor příznaků.

        Args:
            features: Slovník číselných příznaků (např. velikost, entropie,
                přípona, hloubka). Stub jejich hodnoty zatím nevyhodnocuje.

        Returns:
            Desetinné skóre z intervalu ``0.0`` až ``1.0``.
        """
        _ = features  # Rezervováno pro budoucí scikit-learn pipeline.
        return round(self._rng.random(), 4)

    def predict_detail(self, features: Mapping[str, float]) -> PredictionResult:
        """Vrátí skóre spolu se štítkem a verzí modelu.

        Args:
            features: Slovník číselných příznaků.

        Returns:
            Objekt ``PredictionResult`` s výsledným skóre a klasifikací.
        """
        score = self.predict(features)
        label = "interesting" if score >= self.threshold else "normal"
        return PredictionResult(
            score=score,
            label=label,
            model_version=self.MODEL_VERSION,
        )
