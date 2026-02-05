from pdf_parcer.parcer import *
from static.map.filler_v3 import *

if __name__ == '__main__':
    clin_rec_path = Path("D:/Projects/CurrentProjects/Python/testParcer/static/data/Федеральные "
                         "клинические рекомендации Переломы проксимального отдела бедренной кости утверждены в 2019 году.pdf")
    json_path = Path("./static/json/clinical recommendations/clinical_recommendations.raw.json")

    parcer(clin_rec_path, json_path)
    normalize_json_pages("./static/json/clinical recommendations/clinical_recommendations.raw.json",
                        "./static/json/clinical recommendations/clinical_recommendations.normalized.json")

    graph, report = main(
        questionnaire="./static/json/tmp/questionnaire.cleaned_for_review.json", # зачищенный/сырой json
        text="./static/json/clinical recommendations/clinical_recommendations.normalized.json", # текст json
        mapping="./static/map/maps/mapping_prox_femur.v2.yaml", # разметка
        out="./static/out/outquestionnaire.filled.json",   # вывод, можно None, тогда не пишет файл
        strict=True,
        only_empty=False,
        keep_citations=False,
    )

    print(report)