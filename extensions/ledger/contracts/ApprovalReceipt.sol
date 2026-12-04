// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title ApprovalReceipt — Append-only human decision receipt registry (E05-D)
/// @notice kindCode: 1=approval, 2=rejection, 3=edit-and-approve, 4=closure, 5=model_promotion
contract ApprovalReceipt {
    struct ReceiptRecord {
        uint8 kindCode;
        bytes32 digest;
        uint256 anchoredAt;
        bool exists;
    }

    mapping(bytes32 => ReceiptRecord) private receipts;

    event ReceiptAnchored(
        bytes32 indexed receiptId,
        uint8 indexed kindCode,
        bytes32 digest
    );

    function anchorReceipt(
        bytes32 receiptId,
        uint8 kindCode,
        bytes32 digest
    ) external {
        require(receiptId != bytes32(0), "receiptId required");
        require(kindCode >= 1 && kindCode <= 5, "kindCode must be 1..5");
        require(digest != bytes32(0), "digest required");
        require(!receipts[receiptId].exists, "receipt already anchored");

        receipts[receiptId] = ReceiptRecord({
            kindCode: kindCode,
            digest: digest,
            anchoredAt: block.timestamp,
            exists: true
        });

        emit ReceiptAnchored(receiptId, kindCode, digest);
    }

    function getReceipt(bytes32 receiptId)
        external
        view
        returns (
            uint8 kindCode,
            bytes32 digest,
            uint256 anchoredAt,
            bool exists
        )
    {
        ReceiptRecord memory r = receipts[receiptId];
        return (r.kindCode, r.digest, r.anchoredAt, r.exists);
    }
}
