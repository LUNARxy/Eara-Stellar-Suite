import http from "./Http-common";
import { apiPath, idSegment, slugSegment, textSegment } from "./apiPath";


class SignatureServices {


    getContractForSignature(invest_slug, document_name, language = "") {
        // `document_name` is free text (it can contain spaces and accents), so it
        // is encoded rather than validated as an identifier (task 12.4).
        return http.get(apiPath(
            "v1/private/signature/get_by_document_name",
            slugSegment(invest_slug, "invest_slug"),
            textSegment(document_name, "document_name"),
        ), {params: {language: language}})
    }

    modifyContract(invest_slug, document_name) {
        return http.get(apiPath(
            "v1/private/signature/modify_contract",
            slugSegment(invest_slug, "invest_slug"),
            textSegment(document_name, "document_name"),
        ))
    }
    attachSignature(document_name, image, num_tokens, invest_slug, language) {
        const form = new FormData();
        form.append('image_data', image);
        form.append('num_tokens', num_tokens);
        form.append('language', language);
        return http.post(apiPath(
            "v1/private/signature/attach_signature",
            slugSegment(invest_slug, "invest_slug"),
            textSegment(document_name, "document_name"),
        ), form)
    }

    getFinishedContract(signature_id) {
        return http.get(apiPath("v1/private/signature/document", idSegment(signature_id, "signature_id")))
    }

    getResignContrct(signature_id) {
        return http.get(apiPath("v1/private/signature/has_resign_contract", idSegment(signature_id, "signature_id")))
    }

    attachSignatureResign(document_name, image, signature_id, economic_check_selected, other_economic_text, capital_check_selected, other_capital_text, bank) {
        const form = new FormData();
        form.append('image_data', image);
        form.append('economic_check_selected', economic_check_selected);
        form.append('other_economic_text', other_economic_text);
        form.append('capital_check_selected', capital_check_selected);
        form.append('other_capital_text', other_capital_text);
        form.append('bank', bank);
        return http.post(apiPath(
            "v1/private/signature/attach_signature_resign",
            textSegment(document_name, "document_name"),
            idSegment(signature_id, "signature_id"),
        ), form)
    }

    getHasToResignContract() {
        return http.get("v1/private/signature/has_to_resign_any_contract")
    }


}

export default new SignatureServices();
