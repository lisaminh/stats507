# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = [
#     "numpy",
#     "tabk @ git+https://github.com/mrbakhtyari/TabK.git@35ba5c9aa784dd98281222ae66bc456700142b8d",
#     "torch @ https://download-r2.pytorch.org/whl/cpu/torch-2.9.1%2Bcpu-cp313-cp313-manylinux_2_28_x86_64.whl#sha256=39b3dff6d8fba240ae0d1bede4ca11c2531ae3b47329206512d99e17907ff74b",
# ]
# ///

import csv
from pathlib import Path
import sys

import numpy as np
from tabk import TabK

input_path = Path(sys.argv[1])
X = np.loadtxt(input_path, delimiter=",", skiprows=1, dtype="float32", ndmin=2)
if X.shape[1] != 30 or not 100 <= len(X) <= 2500:
    raise ValueError("Expected 100 to 2500 events with 30 daily values each")

model = TabK.from_pretrained("mrbakhtyari/TabK", revision="dc91fd69e0121bd8ca416279c436654c4c86e8c0")
probabilities = model.predict_proba(X)
predicted_k = int(model.k_values[probabilities.argmax()])
output_path = input_path.with_name("tabk_output.csv")
with output_path.open("w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(["k", "probability", "selected"])
    for k, probability in zip(model.k_values, probabilities):
        writer.writerow([k, float(probability), k == predicted_k])

print(f"TabK predicts {predicted_k} regimes from {len(X):,} events.")
print(f"Saved {output_path}")
