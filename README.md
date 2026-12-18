# FusionFoil

FusionFoil is an Autodesk Fusion add-in that creates airfoil splines from two sketch points. It supports NACA 4-digit sections and the MH 60 profile. The add-in can refresh airfoils after parameter changes and when you run **Compute All**.

## Install the add-in

1. In Fusion, open **Utilities → Scripts and Add-Ins** and create a Python add-in named `FusionFoil`. Stop it if it is running.
2. In the add-in folder Fusion created, replace `FusionFoil.py` with [Source/FusionFoil.py](Source/FusionFoil.py) and `FusionFoil.manifest` with the [repository manifest](FusionFoil.manifest). Keep both files next to each other.
3. Run **FusionFoil** from the **Add-Ins** tab. Enable **Run on Startup** if you want it to start with Fusion.

## Create and update an airfoil

1. Edit a sketch with two distinct points marking the leading and trailing edges. The endpoints of a dimensioned construction line work well.
2. Choose **Sketch → Create → Airfoil**, select the chord points, and set the profile and fit point count.
3. Enable **Auto-update** to refresh the airfoil after its inputs change and Fusion returns to Select. While you edit a sketch, automatic refresh is limited to that sketch.
4. With the add-in running, run **Compute All** to check the airfoils in the active design, including those with **Auto-update** disabled. Finish any active sketch edit first to refresh the entire design in one pass.

## Develop locally

The Fusion API (`adsk`) is provided by Autodesk Fusion. You can check Python syntax and validate the manifest outside Fusion with these commands from the repository root.

```sh
python -m py_compile Source/FusionFoil.py
python -m json.tool FusionFoil.manifest
```

To verify changes in Fusion, create an airfoil with **Auto-update** off, change the chord dimension, finish the sketch, and run **Compute All**. Check that the spline follows the updated chord points. Repeat with **Auto-update** enabled and check that the spline refreshes after the dimension edit.
