/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _NG_HCI_LE_LINK_H_
#define _NG_HCI_LE_LINK_H_

#include <sys/endian.h>
#include <sys/errno.h>
#include <netgraph/bluetooth/include/ng_hci.h>

/* All accepted event lengths are fixed by the corresponding HCI version. */
static inline int
ng_hci_le_event_handle(uint8_t event, const void *data, size_t len, uint16_t *handle)
{
	size_t expected, offset = 1;

	switch (event) {
	case NG_HCI_LEEV_CON_UPDATE_COMPL:
		expected = sizeof(ng_hci_connection_update_complete_ep);
		break;
	case NG_HCI_LEEV_PHY_UPDATE_COMPLETE:
		expected = sizeof(ng_hci_le_phy_update_complete_ep);
		break;
	case NG_HCI_LEEV_DATA_LENGTH_CHANGE:
		expected = sizeof(ng_hci_le_data_length_change_ep);
		offset = 0;
		break;
	case NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2:
		expected = sizeof(ng_hci_le_data_length_change_ep_v2);
		offset = 0;
		break;
	case NG_HCI_LEEV_READ_REMOTE_FEATURES_COMPL:
		expected = sizeof(ng_hci_le_read_remote_features_ep);
		break;
	case NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL:
		expected = sizeof(ng_hci_le_read_all_remote_features_ep);
		break;
	case NG_HCI_LEEV_REMOTE_CONN_PARAM_REQUEST:
		expected = sizeof(ng_hci_le_remote_conn_param_ep);
		offset = 0;
		break;
	default:
		return (EOPNOTSUPP);
	}
	if (len != expected)
		return (EMSGSIZE);
	*handle = le16dec((const uint8_t *)data + offset);
	return (*handle <= 0x0eff ? 0 : EINVAL);
}

static inline int
ng_hci_le_link_update(struct ng_hci_le_link_info *link, uint8_t event,
    const void *data, size_t len)
{
	uint16_t handle;
	int error = ng_hci_le_event_handle(event, data, len, &handle);

	if (error != 0)
		return (error);
	if (handle != link->connection_handle)
		return (ENOENT);
	switch (event) {
	case NG_HCI_LEEV_CON_UPDATE_COMPL: {
		const ng_hci_connection_update_complete_ep *ep = data;
		if (ep->status != 0)
			break;
		link->interval = le16toh(ep->conn_interval);
		link->latency = le16toh(ep->conn_latency);
		link->supervision_timeout = le16toh(ep->supervision_timeout);
		link->valid |= NG_HCI_LE_LINK_PARAMS;
		break;
	}
	case NG_HCI_LEEV_PHY_UPDATE_COMPLETE: {
		const ng_hci_le_phy_update_complete_ep *ep = data;
		if (ep->status != 0)
			break;
		link->tx_phy = ep->tx_phy;
		link->rx_phy = ep->rx_phy;
		link->valid |= NG_HCI_LE_LINK_PHY;
		break;
	}
	case NG_HCI_LEEV_DATA_LENGTH_CHANGE:
	case NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2: {
		const ng_hci_le_data_length_change_ep_v2 *ep = data;
		uint8_t phys = event == NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2 ? ep->phys : 0;
		struct ng_hci_le_data_limits limits = {
		    .tx_octets = le16toh(ep->v1.max_tx_octets),
		    .tx_time = le16toh(ep->v1.max_tx_time),
		    .rx_octets = le16toh(ep->v1.max_rx_octets),
		    .rx_time = le16toh(ep->v1.max_rx_time) };
		if (phys == 0) {
			link->gfsk = limits;
			link->valid |= NG_HCI_LE_LINK_GFSK;
		} else if (phys == 1) {
			link->hdt = limits;
			link->valid |= NG_HCI_LE_LINK_HDT;
		} else
			return (EINVAL);
		break;
	}
	case NG_HCI_LEEV_READ_REMOTE_FEATURES_COMPL: {
		const ng_hci_le_read_remote_features_ep *ep = data;
		if (ep->status == 0) {
			memcpy(link->features, ep->features, sizeof(ep->features));
			link->valid |= NG_HCI_LE_LINK_FEATURES;
		}
		break;
	}
	case NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL: {
		const ng_hci_le_read_all_remote_features_ep *ep = data;
		size_t bytes;
		if (ep->status != 0)
			break;
		if (ep->max_valid_page > ep->max_remote_page ||
		    ep->max_valid_page > NG_HCI_LE_MAX_FEATURE_PAGE ||
		    ep->max_remote_page > NG_HCI_LE_MAX_FEATURE_PAGE)
			return (EINVAL);
		bytes = 8 + ep->max_valid_page * 24;
		memset(link->features, 0, sizeof(link->features));
		memcpy(link->features, ep->features, bytes);
		link->max_remote_page = ep->max_remote_page;
		link->max_valid_page = ep->max_valid_page;
		link->valid |= NG_HCI_LE_LINK_FEATURES | NG_HCI_LE_LINK_EXT_FEATURES;
		break;
	}
	default:
		return (EOPNOTSUPP);
	}
	return (0);
}

/* Legacy connection update units are 1.25 ms and 10 ms respectively. */
static inline bool
ng_hci_le_conn_params_valid(const ng_hci_le_remote_conn_param_ep *ep)
{
	uint32_t min = le16toh(ep->interval_min);
	uint32_t max = le16toh(ep->interval_max);
	uint32_t latency = le16toh(ep->latency);
	uint32_t timeout = le16toh(ep->timeout);

	return (min >= 6 && min <= max && max <= 3200 && latency <= 499 &&
	    timeout >= 10 && timeout <= 3200 && timeout * 8 > 2 * (latency + 1) * max);
}
#endif
